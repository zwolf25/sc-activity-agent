"""Creates new WOs on schedule. Each day it rolls how many WOs each enabled location gets, spreads them over activity hours,
and at each slot creates one WO (Subscriber API) and persists its full plan for the engine."""
import datetime as dt
import json
import time
from zoneinfo import ZoneInfo

from . import assets, content, generator, photos, planner
from .alerts import Alerts
from .client import ScError
from .engine import add_plan

DASH_TTL = 3600   # B-91: how long the user's dashboard is trusted before the profile is read again
DEFAULT_AREA = 3          # SALES FLOOR: accepts every item of DOORS, HVAC and GENERAL MAINTENANCE on dashboard 3151
RANK_TTL = 24 * 3600
ISSUES_TTL = 24 * 3600   # the dashboard issue list is re-read daily, so a list a user loads in ServiceChannel shows up within a day


def user_dashboard(store, app, user, now, force=False):
    """Read the user's default dashboard from GET /users/current/profile (api-notes 2026-11-05). Cached per user for DASH_TTL.
    Returns {"id", "name", "at"}; raises ScError(409) when the profile names none."""
    cache = store.get("user_dashboard") or {}
    hit = cache.get(user[0])
    if hit and not force and now - hit["at"] < DASH_TTL:
        return hit
    prof = (app.call(user, "GET", "/users/current/profile", None, action="dashboard") or {}).get("UserProfile") or {}
    did = prof.get("DefaultScUserSetupId")
    if not did:
        raise ScError(409, f"{user[0]} has no dashboard assigned in ServiceChannel", "/users/current/profile")
    name = next((d.get("Name", "") for d in prof.get("Dashboards") or [] if d.get("SetupId") == did), "")
    cache[user[0]] = {"id": did, "name": name, "at": now}
    store.put("user_dashboard", cache)
    return cache[user[0]]


def check_user(store, app, user, subscriber_id, now, force=True):
    """B-92: read one Subscriber user's own dashboard and, when the Subscriber ID is known, its issue list. Returns and stores
    {user, id, name, list, error} in settings key dashboard_info (username -> row). `id` is None when the user has no readable dashboard,
    and the console then refuses to tick Create WOs for that user."""
    row = {"user": user[0], "id": None, "name": "", "list": "", "error": ""}
    try:
        d = user_dashboard(store, app, user, now, force=force)
        row.update(id=d["id"], name=d["name"])
        if subscriber_id:
            heads = app.call(user, "GET", f"/api/subscribers/{subscriber_id}/issuelist/headers", action="dashboards")["Headers"]
            row["list"] = next((h["Name"] for h in heads if h["DashboardId"] == d["id"]), "")
    except (ScError, OSError) as e:
        row["error"] = f"Could not reach ServiceChannel: {e}" if isinstance(e, OSError) else str(getattr(e, "body", None) or e)
    info = store.get("dashboard_info") or {}
    if not isinstance(info, dict):   # v0.20.0/1 stored a list
        info = {}
    info[user[0]] = row
    store.put("dashboard_info", info)
    return row


def check_users(store, subscriber_id, now, force=True):
    """check_user for every Subscriber user. Used by the Subscriber ID form and Check setup."""
    from .client import ScApp
    return [check_user(store, ScApp(store.get("env"), r["client_id"], store.dec(r["client_secret"]), store=store, role="subscriber"),
                       (r["username"], store.dec(r["password"])), subscriber_id, now, force)
            for r in store.db.execute("SELECT u.username, u.password, c.client_id, c.client_secret FROM users u JOIN connections c ON c.id=u.conn_id "
                                      "WHERE c.side='subscriber' ORDER BY u.id").fetchall()]   # fetchall: see our_trades


FAIL_ALERT = 3   # B-86: failed creates in a row before an alert is sent


class Creator:
    def __init__(self, store, rt, rng, clock=time.time):
        self.store, self.rt, self.rng, self.clock = store, rt, rng, clock
        self._pinned = None
        self.resolves = {}   # (location db id, problem type, item, problem) -> bool

    # --- API reads (Subscriber) ---
    def _sub(self, loc):
        if self._pinned:   # B-92: one user for the whole create, so the pool, issuechoice and POST all see the same dashboard
            return self._pinned
        return self.rt.user_for(loc["store_id"], "create")

    def _get(self, loc, path, params=None):
        app, user = self._sub(loc)
        return app.call(user, "GET", path, params, action="create_lookup")

    def dashboard(self, loc):
        """B-91: the dashboard of the Subscriber user that creates WOs. POST /workorders resolves issues on that user's own dashboard, so the
        agent draws from it instead of a dashboard chosen here. Falls back to the last known value when the profile cannot be read."""
        app, user = self._sub(loc)
        try:
            return user_dashboard(self.store, app, user, self.clock())["id"]
        except (ScError, OSError):
            hit = (self.store.get("user_dashboard") or {}).get(user[0])
            if hit:
                return hit["id"]
            raise

    def _header_id(self, loc, dashboard):
        known = self.store.get("header_ids", {})
        if str(dashboard) not in known:
            for h in self._get(loc, f"/api/subscribers/{loc['subscriber_id']}/issuelist/headers")["Headers"]:
                known[str(h["DashboardId"])] = h["Id"]
            self.store.put("header_ids", known)
        return known[str(dashboard)]

    def _issues(self, loc, dashboard):
        f = self.store.dir / f"issuelist-{dashboard}.json"
        if not f.exists() or self.clock() - f.stat().st_mtime > ISSUES_TTL:
            f.write_text(json.dumps(self._get(loc, f"/api/subscribers/{loc['subscriber_id']}/storedashboards/{dashboard}/issuelist")))
        return generator.issues(json.loads(f.read_text()))

    def our_trades(self, loc, force=False):
        """Trades where Rank 1 at this location is one of our provider connections. Cached for RANK_TTL; force re-reads now."""
        cache = self.store.get("rank1", {})
        hit = cache.get(loc["store_id"])
        if hit and "owners" in hit and not force and self.clock() - hit["at"] < RANK_TTL:   # no owners = an older cache entry: re-read
            return set(hit["trades"]) - set(self.store.get("rank1_foreign", {}).get(loc["store_id"], []))
        owners = {}   # trade -> provider id, so a WO's provider-side steps run as that provider's users
        get = lambda p: self._get(loc, p)
        # fetchall: a query left open across API calls pins an old snapshot, and the next api_log write fails with "database is locked"
        for c in self.store.db.execute("SELECT provider_id FROM connections WHERE side='provider' AND provider_id IS NOT NULL").fetchall():
            for t in generator.rank_one_trades(get, loc["subscriber_id"], c["provider_id"], loc["db_id"]):
                owners.setdefault(t, c["provider_id"])
        trades = set(owners) - set(self.store.get("rank1_foreign", {}).get(loc["store_id"], []))
        if trades:   # never cache an empty answer: a transient API blip would block creation for a day
            cache[loc["store_id"]] = {"at": self.clock(), "trades": sorted(trades), "owners": owners}
            self.store.put("rank1", cache)
        return trades

    def _our_provider_ids(self):
        return {c["provider_id"] for c in self.store.db.execute("SELECT provider_id FROM connections WHERE side='provider' AND provider_id IS NOT NULL")}

    def _assigned_provider(self, app, user, wo_id):
        """The provider ServiceChannel actually gave the new WO to, or None if it cannot be read."""
        try:
            p = (app.call(user, "GET", f"/workorders/{wo_id}", action="check_provider", wo=wo_id) or {}).get("Provider")
        except ScError:
            return None
        return int((p.get("Id") if isinstance(p, dict) else p) or 0) or None

    def _foreign(self, loc, trade, wo_id, actual):
        """The WO went to a provider we have no connection for (our Rank 1 read was wrong): cancel it, stop creating this trade here, say why."""
        foreign = self.store.get("rank1_foreign", {})
        foreign[loc["store_id"]] = sorted({*foreign.get(loc["store_id"], []), trade})
        self.store.put("rank1_foreign", foreign)
        try:
            app, user = self._sub(loc)
            app.call(user, "PUT", f"/workorders/{wo_id}/status", action="cancel", wo=wo_id, write=True,
                     body={"Status": {"Primary": "COMPLETED", "Extended": "CANCELED"}, "Note": "Cancelled by SC Activity Agent: assigned to a provider it cannot act for"})
        except ScError:
            pass
        raise ScError(409, f"WO {wo_id} at {loc['store_id']} went to provider {actual}, which is not one of your Provider connections. It was cancelled and {trade} is skipped at this location until you press 'Re-read contracts' on Locations", "create")

    def resync(self, loc):
        """Re-read Rank 1 now and record which trades on the location's issue list are skipped because another provider is Rank 1."""
        foreign = self.store.get("rank1_foreign", {})
        if foreign.pop(loc["store_id"], None):   # the user asked for a fresh read: give a skipped trade another chance
            self.store.put("rank1_foreign", foreign)
        ours = self.our_trades(loc, force=True)
        listed = {i["trade"] for i in self._issues(loc, self.dashboard(loc))}
        cache = self.store.get("rank1", {})
        if loc["store_id"] in cache:
            cache[loc["store_id"]]["skipped"] = sorted(listed - ours)
            self.store.put("rank1", cache)
        return ours

    def _resolves(self, loc, issue):
        """True if POST /workorders can resolve this issue. The POST looks the issue up on the location's own dashboard, not the
        IssueListHeaderId we send, and issuechoice without setupId does the same lookup read-only. A 400 here is the 502 a create would
        hit, which would leave a VOID shell."""
        key = (self._sub(loc)[1][0], loc["db_id"], issue["problem_type"], issue["item"], issue["problem"])
        if key not in self.resolves:
            try:
                self._get(loc, "/issuelist/issuechoice", {"problemType": issue["problem_type"], "equipmentType": issue["item"],
                                                          "problemCode": issue["problem"], "locationId": loc["db_id"]})
                self.resolves[key] = True
            except ScError as e:
                if e.status != 400:
                    raise
                self.resolves[key] = False
        return self.resolves[key]

    # --- daily slots ---
    def _roll_day(self, loc):
        """Roll the creation times from the first unrolled day through the Sunday of next week (0.34.0), so the Dashboard can show both weeks.
        `day[store_id]` is the last day rolled; a value saved by an older version (today's date) reads the same way."""
        b = {**planner.DEFAULTS, **self.store.get("behavior", {})}
        tz = ZoneInfo(loc["tz"] or "America/New_York")
        today = dt.datetime.fromtimestamp(self.clock(), tz).date()
        last = today - dt.timedelta(days=today.weekday()) + dt.timedelta(days=13)
        slots = self.store.get("create_slots", {"day": {}, "due": []})
        done = slots["day"].get(loc["store_id"])
        first = max(dt.date.fromisoformat(done) + dt.timedelta(days=1), today) if done else today
        if first > last:
            return slots
        slots["day"][loc["store_id"]] = last.isoformat()
        for k in range((last - first).days + 1):
            day = first + dt.timedelta(days=k)
            n = generator.daily_count(self.rng, b["wo_per_month"], day, b["days"])
            lo = dt.datetime.combine(day, dt.time(int(b["hours_start"])), tz).timestamp()
            hi = dt.datetime.combine(day, dt.time(min(int(b["hours_end"]), 23)), tz).timestamp() - 1800
            slots["due"] += [{"loc": loc["store_id"], "at": self.rng.uniform(lo, max(lo, hi))} for _ in range(n)]
        self.store.put("create_slots", slots)
        return slots

    def tick(self):
        """Create at most one WO per call. Returns [(store_id, sc_id or error)]."""
        if self.store.get("paused_at") is not None:
            return []
        out = []
        stale = self.clock() - 86400   # a pause or sleep over several days must not release the whole backlog of slots at once (the week is rolled ahead since 0.34.0)
        old = self.store.get("create_slots")
        if old and any(s["at"] < stale for s in old["due"]):
            self.store.put("create_slots", {**old, "due": [s for s in old["due"] if s["at"] >= stale]})
        for loc in self.store.db.execute("SELECT * FROM locations WHERE enabled=1").fetchall():   # fetchall: see our_trades
            slots = self._roll_day(loc)
            due = [s for s in slots["due"] if s["loc"] == loc["store_id"] and s["at"] <= self.clock()]
            if not due or out:
                continue
            slots["due"].remove(due[0])   # drop first: a failed create is never retried blindly (it leaves a VOID shell)
            self.store.put("create_slots", slots)
            if not planner.in_window(self.clock(), {**planner.DEFAULTS, **self.store.get("behavior", {})}, loc["tz"] or "America/New_York"):
                self._avoided(loc, "its time is outside the activity days and hours now (Behavior changed today, or the agent resumed after hours)")   # dropped, not held: the volume was meant for the old window
                continue
            try:
                out.append((loc["store_id"], self.create(loc) or "avoided, see the audit log"))
                self.store.put("create_streak", 0)
            except ScError as e:
                self.failed(loc, e)
                out.append((loc["store_id"], str(e)))
        return out

    def failed(self, loc, e):
        """Count a failed create toward the alert streak and keep it in the last 20 creation errors."""
        streak = (self.store.get("create_streak") or 0) + 1
        self.store.put("create_streak", streak)
        if streak >= FAIL_ALERT:
            Alerts(self.store).create_failed(streak, loc["store_id"], e)
        errs = self.store.get("create_errors", [])[-19:]
        errs.append({"at": self.clock(), "location": loc["store_id"], "error": str(e)})
        self.store.put("create_errors", errs)

    def pin(self, loc):
        """B-92: one Subscriber user for every lookup and create that follows. Returns self."""
        self._pinned = self.rt.user_for(loc["store_id"], "create")
        return self

    def create(self, loc, avoid=True):
        """Returns the new WO id, or None when B-29 avoided it. avoid=False skips both avoid checks (the smoke run needs a WO)."""
        self._pinned = self.rt.user_for(loc["store_id"], "create")
        try:
            return self._create(loc, avoid)
        finally:
            self._pinned = None

    def _avoided(self, loc, why):
        log = self.store.get("changes", [])[-49:]
        log.append({"at": self.clock(), "what": f"create avoided at {loc['store_id']}: {why}"})
        self.store.put("changes", log)

    def _duplicate(self, loc, issue, dashboard):
        """B-29: tracking number of an open WO with the same issue at this location, or None. A failed lookup never blocks a create."""
        app, user = self._sub(loc)
        try:
            rows = app.call(user, "POST", "/subscribers/current/servicerequest/duplicates/open", action="duplicate_check", write=False, body={
                "LocationId": loc["db_id"], "SetupId": dashboard, "AreaId": self.store.get("area_id", DEFAULT_AREA), "ProblemType": issue["problem_type"],
                "EquipmentType": issue["item"], "ProblemCode": issue["problem"], "TradeId": issue["trade_id"], "DaysOfHistoryToDisplay": 30,
                "PageIndex": 1, "PageSize": 10})   # PageIndex is 1-based; 0 is a 500 (api-notes B-29)
        except ScError:
            return None
        return next((r.get("TrackingNumber") for r in rows if isinstance(r, dict)), None) if isinstance(rows, list) else None

    def _solved(self, loc, issue):
        """B-29: record the issue as solved by troubleshooting instead of creating a WO. False when it cannot (no CategoryId) or the call fails,
        so the caller creates the WO as usual. The effect on ServiceChannel's counts is unverified: the API has no read-back."""
        if not issue["category_id"]:
            return False
        app, user = self._sub(loc)
        try:
            app.call(user, "POST", "/workorders/solvedissue", action="solved_issue", write=True, body={
                "LocationId": loc["db_id"], "Source": "Web", "Type": "DecisionTree", "Category": issue["category"], "CategoryId": issue["category_id"],
                "Trade": issue["trade"], "TradeId": issue["trade_id"], "Priority": issue["priority"], "ProblemCode": issue["problem"],
                "ProblemDescription": f"{issue['problem']} - {issue['item']}"})
            return True
        except ScError:
            return False

    def _create(self, loc, avoid=True):
        dashboard = self.dashboard(loc)
        ours = self.our_trades(loc)
        pool = generator.eligible(self._issues(loc, dashboard), ours)
        if not pool:
            raise ScError(409, f"no eligible trade at {loc['store_id']} (no Rank 1 provider connection)", "create")
        b = {**planner.DEFAULTS, **self.store.get("behavior", {})}
        if b["followup_incident"] and self.rng.random() * 100 < b["followup_incident"]:
            parent = self._incident_parent(loc, dashboard, ours)
            if parent:
                issue, kw = parent
                return self._make(loc, issue, **kw)
        for key, lo, hi in (("recall", 0, 30), ("repeat_issue", 30, 90)):   # B-28 before B-13: a recall wins when both roll
            if b[key] and self.rng.random() * 100 < b[key]:
                hit = self._prior(loc, ours, lo, hi, self._issues(loc, dashboard))
                if hit:
                    issue, prior = hit
                    return self._make(loc, issue, asset=prior["ctx"].get("asset_id"), prior=(key, prior["sc_id"]))
        issue = None
        for _ in range(8):   # redraw until one resolves on the location's dashboard; bounded to stay under the rate limit
            cand = generator.pick(self.rng, pool, self.store.get("trade_mix"))
            if self._resolves(loc, cand):
                issue = cand
                break
            pool = [i for i in pool if (i["problem_type"], i["item"], i["problem"]) != (cand["problem_type"], cand["item"], cand["problem"])]
        if not issue:
            raise ScError(409, f"no issue resolves on the dashboard of {loc['store_id']}", "create")
        if avoid:   # only an ordinary create: a B-27 child, incident, repeat or recall never reaches here, so a child is never matched to its parent
            dup = self.store.get("dup_check", True) and self._duplicate(loc, issue, dashboard)
            if dup:
                self._avoided(loc, f"{issue['problem']} - {issue['item']} is already open on WO {dup}")
                return None
            if b["solved_issue"] and self.rng.random() * 100 < b["solved_issue"] and self._solved(loc, issue):
                self._avoided(loc, f"{issue['problem']} - {issue['item']} solved by troubleshooting")
                return None
        return self._make(loc, issue)

    def _prior(self, loc, ours, lo, hi, all_issues):
        """B-13, B-28: a finished WO of ours at this location, `lo` to `hi` days old, whose issue still resolves on the dashboard and has fewer than
        3 repeats or recalls already. Returns (issue, row with ctx dict) or None."""
        now = self.clock()
        rows = self.store.db.execute(
            "SELECT sc_id, trade, ctx FROM work_orders w WHERE location=? AND state!='cancelled' AND created_at BETWEEN ? AND ? "
            "AND json_extract(ctx,'$.repeat_of') IS NULL AND json_extract(ctx,'$.recall_of') IS NULL "
            "AND EXISTS (SELECT 1 FROM steps s WHERE s.wo_id=w.id AND s.kind='check_out' AND s.state='done')",
            (loc["store_id"], now - hi * 86400, now - lo * 86400)).fetchall()
        rows = [dict(r, ctx=json.loads(r["ctx"])) for r in rows]
        self.rng.shuffle(rows)
        for r in rows:
            c = r["ctx"]
            issue = c.get("equipment") and generator.find(all_issues, c["equipment"], c.get("issue", ""))
            if not issue or issue["trade"] not in ours or not self._resolves(loc, issue):
                continue
            n = self.store.db.execute("SELECT COUNT(*) FROM work_orders WHERE location=? AND (json_extract(ctx,'$.repeat_of')=? OR json_extract(ctx,'$.recall_of')=?)",
                                      (loc["store_id"], r["sc_id"], r["sc_id"])).fetchone()[0]
            if n < 3:
                return issue, r
        return None

    def _incident_parent(self, loc, dashboard, ours):
        """B-27 Scenario B: (Disaster Recovery issue, make kwargs) for a new incident parent, or None when this location already has an
        open incident or the parent issue is not ours there (the WO then falls back to an ordinary one)."""
        # B-131: open = the parent or one of its children still has a step to run; a finished incident must not block this location for good
        open_one = self.store.db.execute(
            "SELECT 1 FROM work_orders p WHERE p.location=? AND p.state='active' AND json_extract(p.ctx,'$.incident') IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM work_orders w JOIN steps s ON s.wo_id=w.id WHERE w.state='active' AND s.state IN ('pending','failed') "
            "AND (w.id=p.id OR json_extract(w.ctx,'$.parent')=p.sc_id))", (loc["store_id"],)).fetchone()
        issue = generator.find(self._issues(loc, dashboard), *generator.INCIDENT_PARENT)
        if open_one or not issue or issue["trade"] not in ours or not self._resolves(loc, issue):
            return None
        key = self.rng.choice(sorted(generator.INCIDENTS))
        damage = generator.INCIDENTS[key]["damage"]
        rows = [generator.find(self._issues(loc, dashboard), item, problem) for _, item, problem in generator.INCIDENTS[key]["rows"]]
        trades = sorted({r["trade"].strip().lower() for r in rows if r and r["trade"] in ours})
        start = self.clock() + self.rng.randint(3600, 3 * 3600)   # the assessment visit is the same day
        return issue, dict(role="incident", start=start, desc=f"Incident: {damage}. Assess the damage and list the work each trade needs.",
                           ctx={"incident": key, "damage": damage, "trades_needed": ", ".join(trades) or "general repairs"},
                           cfg={"proposal_rate": 0, "first_time_fix": 100, "decline": 0, "no_show": 0, "reschedule": 0})

    def followup_issue(self, loc, trade):
        """B-27 Scenario A: an issue in a trade that a finding on a `trade` WO would call for, ours at this location and resolving on the
        dashboard, or None. Issues that name no problem (Other, bids) and the incident parent issue are left out, since the finding note quotes the problem."""
        pool = generator.eligible(self._issues(loc, self.dashboard(loc)), self.our_trades(loc))
        for t in generator.FOLLOWUP_TRADES.get(trade.upper(), []):
            cands = [i for i in pool if i["trade"] == t and i["problem"].strip().lower() not in content.GENERIC_ISSUES and "bid" not in i["problem"].lower()
                     and (i["item"].strip(), i["problem"].strip()) != generator.INCIDENT_PARENT]
            for i in self.rng.sample(cands, min(3, len(cands))):   # bounded issuechoice reads
                if self._resolves(loc, i):
                    return i
        return None

    def incident_rows(self, loc, key):
        """B-27 Scenario B: [(phase, issue)] of the template rows that exist in the issue list, are in a trade ours at this location and resolve."""
        all_issues, ours = self._issues(loc, self.dashboard(loc)), self.our_trades(loc)
        out = []
        for phase, item, problem in generator.INCIDENTS[key]["rows"]:
            i = generator.find(all_issues, item, problem)
            if i and i["trade"] in ours and self._resolves(loc, i):
                out.append((phase, i))
        return out

    def create_linked(self, loc, issue, parent, desc, start=None, ctx=None, asset=None):
        """B-27: create a child of WO `parent` (FollowupWorkOrder on the create) with its own plan. The caller pins the user (pin)."""
        return self._make(loc, issue, role="child", parent=parent, desc=desc, start=start, ctx=ctx, asset=asset)

    def _make(self, loc, issue, role=None, parent=None, desc=None, start=None, ctx=None, cfg=None, asset=None, prior=None):
        """Create one WO for `issue` and save its plan. start: a known visit time (B-27 children and incident parents). parent: link the new
        WO as a child of that WO. asset: attach this asset after the create (fail-soft), in place of the asset_on_create roll. prior: ("repeat_issue" or "recall", earlier WO id), B-13 and B-28; a recall sends RecallWorkOrder."""
        now = self.clock()
        dashboard = self.dashboard(loc)
        area = self.store.get("area_id", DEFAULT_AREA)
        b = {**planner.DEFAULTS, **self.store.get("behavior", {})}
        tz = loc["tz"] or "America/New_York"
        # an EMERGENCY issue is the one case where we pick a same-day ETA; every behavior then keys off that ETA, not the label
        hrs = b["emergency_hours"]
        eta = start if start is not None else now + self.rng.randint(1800, max(1800, int(hrs * 3600 * 0.9))) if issue["priority"] == "EMERGENCY" and hrs else None
        plan = planner.build_plan(self.rng, now, {**b, **(cfg or {})}, tz, eta=eta, role=role)
        first_in = next((s["payload"]["from_ts"] for s in plan if s["kind"] == "reschedule"), None) \
            or next((s["due_at"] for s in plan if s["kind"] == "check_in"), now + 2 * 86400)   # a rescheduled WO is created with its original date; a declined one has no visit
        sched = dt.datetime.fromtimestamp(first_in, ZoneInfo(tz))
        locd = {"subscriber_id": loc["subscriber_id"], "id": loc["db_id"], "store_id": loc["store_id"]}
        body = generator.payload(issue, locd, self._header_id(loc, dashboard), area, sched.replace(tzinfo=None),
                                 dt.datetime.fromtimestamp(now, ZoneInfo(tz)).replace(tzinfo=None), test=bool(self.store.get("test_flag", False)))
        if desc:
            body["Description"] = desc
        if parent:
            body["FollowupWorkOrder"] = parent   # links the new WO as a child (SB2 spike 2026-11-29)
        if prior and prior[0] == "recall":
            body["RecallWorkOrder"] = prior[1]   # accepted on SB2, display unverified (api-notes B-28)
        given, asset = asset, None
        if not given and b["asset_on_create"] and self.rng.random() * 100 < b["asset_on_create"]:
            asset = assets.pick(self.store, self.rng, loc["store_id"], issue["item"])
        if asset:
            body["AssetId"] = asset
        app, user = self._sub(loc)
        r = app.call(user, "POST", "/workorders", body=body, action="create_wo", write=True)
        actual = self._assigned_provider(app, user, r["id"])
        if actual and actual not in self._our_provider_ids():
            self._foreign(loc, issue["trade"], r["id"], actual)
        ctx = dict(trade=issue["trade"], issue=issue["problem"], location=loc["name"] or loc["store_id"],
                   sched_day=sched.strftime("%A"), eta=sched.strftime("%I:%M %p").lstrip("0"),
                   eta_end=(sched + dt.timedelta(hours=2)).strftime("%I:%M %p").lstrip("0"), area="sales floor",
                   equipment=issue["item"], amount="", nte=issue["nte"], category=issue["category"], **(ctx or {}))
        if parent:
            ctx["parent"] = parent
        if prior:
            ctx["recall_of" if prior[0] == "recall" else "repeat_of"] = prior[1]
        if given and self._attach_asset(app, user, r["id"], given):
            asset = given
        if asset:
            ctx["asset_id"] = asset
        pid = self.store.get("rank1", {}).get(loc["store_id"], {}).get("owners", {}).get(issue["trade"])
        if actual and actual in self._our_provider_ids():
            pid = actual   # ServiceChannel's routing wins over our Rank 1 cache
        if pid:
            ctx["provider_id"] = pid
        if issue.get("attach_required") or self.rng.random() * 100 < b["photo_before"]:   # B-95: an issue that requires an attachment gets its before photo whatever the slider says
            self._attach_before(app, user, r["id"], issue["trade"], ctx, loc["store_id"])
        add_plan(self.store, loc["store_id"], issue["trade"], r["id"], plan, ctx, now)
        if parent:
            self._spend_slot(loc)
        return r["id"]

    def _spend_slot(self, loc):
        """B-124: a linked child takes one of the location's creation slots left today (the latest one), so `wo_per_month` stays the total volume.
        With none left, the day simply runs over: the daily limit in `caps.py` still counts it."""
        slots = self.store.get("create_slots", {"day": {}, "due": []})
        tz = ZoneInfo(loc["tz"] or "America/New_York")
        day = dt.datetime.fromtimestamp(self.clock(), tz).replace(hour=0, minute=0, second=0, microsecond=0)
        lo, hi = day.timestamp(), (day + dt.timedelta(days=1)).timestamp()   # today only: later days are rolled too since 0.34.0
        mine = [s for s in slots["due"] if s["loc"] == loc["store_id"] and lo <= s["at"] < hi]
        if mine:
            slots["due"].remove(max(mine, key=lambda s: s["at"]))
            self.store.put("create_slots", slots)

    def _attach_asset(self, app, user, wo_id, asset):
        """B-27: the parent's asset on a child, after the create, so a refusal only skips the attach instead of leaving a VOID shell."""
        try:
            app.call(user, "PUT", f"/assets/workorders/{wo_id}/attach", action="asset_attach", wo=wo_id, write=True, body={"AssetId": asset})
            return True
        except ScError:   # even a pause: the WO exists, and raising would lose its plan or create it twice on a retry
            return False

    def _attach_before(self, app, user, wo_id, trade, ctx, location):
        """B-52: a before photo on the new WO. The WO already exists, so any refusal (even a pause) is skipped rather than lose its plan."""
        pic = photos.pick(trade, "before", self.rng, issue=f"{ctx.get('equipment', '')} {ctx.get('issue', '')}",
                          avoid=photos.recent(self.store, location))
        if not pic:
            return
        try:
            app.call(user, "POST", f"/workorders/{wo_id}/attachments", action="attach_before", wo=wo_id, write=True,
                     parts=photos.attach_parts(pic, "Photo of the issue", as_list=False))
            ctx["photo_set"] = pic[0]
        except ScError:
            pass


def reroll_future(store, now):
    """After Behavior changes the volume, days or hours: forget the creation times from tomorrow on, so the next tick rolls them again with the new values. Today's stay."""
    slots = store.get("create_slots")
    if not slots:
        return
    for loc in store.db.execute("SELECT store_id, tz FROM locations").fetchall():
        d = dt.datetime.fromtimestamp(now, ZoneInfo(loc["tz"] or "America/New_York"))
        tomorrow = (d + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        slots["due"] = [s for s in slots["due"] if s["loc"] != loc["store_id"] or s["at"] < tomorrow]
        if loc["store_id"] in slots["day"]:
            slots["day"][loc["store_id"]] = d.date().isoformat()
    store.put("create_slots", slots)
