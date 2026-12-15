"""The Runtime the executors share: store, one app per connection, an rng, and user selection."""
import json
import time

from ..client import ScError
from .common import ACTION, Skip


LIMIT_TTL = 3600   # how long a user's approval limits are trusted before the profile is read again
REFUSED_DAYS = 7   # a user a step kind refused is tried last for this long
LIMIT_OF = {"invoice_decide": ("InvoiceLimit", "invoice"), "proposal_decide": ("ProposalLimit", "proposal")}   # step kind -> profile limit, label


def deciding_amount(ctx):
    """The total of the invoice or proposal being decided, saved by invoice_submit or proposal_create as ctx `amount` ("$1,234.56"); 0 when none."""
    try:
        return float(str(ctx.get("amount") or "").replace("$", "").replace(",", ""))
    except ValueError:
        return 0


class Runtime:
    """What handlers need: the store, one ScApp per connection id, and an rng for note text and picks."""

    def __init__(self, store, apps, rng):
        self.store, self.apps, self.rng = store, apps, rng

    def candidates(self, location, step_kind, ctx):
        """Users who can do this step kind (users.can_do); provider-side ones limited to the WO's provider (ctx provider_id)."""
        action = ACTION[step_kind]
        rows = self.store.db.execute(
            "SELECT u.*, c.side, c.provider_id AS pid FROM users u JOIN connections c ON c.id=u.conn_id "
            "WHERE EXISTS (SELECT 1 FROM json_each(u.can_do) WHERE value=?) ORDER BY u.id", (action,)).fetchall()
        pid = ctx.get("provider_id")
        if pid:
            rows = [u for u in rows if u["side"] == "subscriber" or u["pid"] == pid]
        elif len({u["pid"] for u in rows if u["side"] != "subscriber"}) > 1:
            # a guess across providers picks a user who cannot see the WO (saar1: 502/404/917/403 on legacy WOs)
            raise ScError(409, f"WO has no provider_id and {action} could go to more than one provider; refusing to guess", "")
        key, label = LIMIT_OF.get(step_kind, (None, None))
        need = deciding_amount(ctx) if key else 0
        if need:
            rows = [u for u in rows if u["side"] != "subscriber" or self.approval_limit(u, key) >= need]
            if not rows:
                raise ScError(409, f"no user can approve a ${need:,.2f} {label}: every Subscriber user's {label} limit in ServiceChannel is lower. "
                                   "Raise a limit there.", "")
        if not rows:
            who = f" for provider {pid}" if pid else ""
            raise ScError(409, f"no user{who} is set to {action} at {location}. Tick it under Can do on Connections.", "")
        return rows

    def approval_limit(self, u, key, fresh=False):
        """The user's InvoiceLimit or ProposalLimit from their ServiceChannel profile, cached for LIMIT_TTL. The same read keeps the user's
        permission snapshot (B-126: `roles`, `apm`) in the same cache entry. An unreadable profile counts as no limit, so a profile outage
        cannot stall approvals (the failure is cached for 5 minutes, not read again each pick); the 403 rotation in the engine still covers a wrong guess."""
        cache = self.store.get("user_limits") or {}
        old = cache.get(u["username"])
        if old and not fresh and time.time() - old["at"] < LIMIT_TTL:
            return float("inf") if old.get(key) is None else old[key]
        try:
            prof = self.apps[u["conn_id"]].call((u["username"], self.store.dec(u["password"])), "GET", "/users/current/profile", None, action="limits")
            p = (prof or {}).get("UserProfile") or {}
            lims = p.get("Limits") or {}
            hit = {k: float((lims.get(k) or {}).get("Amount") or 0) if lims else None for k, _ in LIMIT_OF.values()}
            hit.update(roles=sorted(p.get("Roles") or []), apm=bool(p.get("AccountPayableManager")), at=time.time())
        except Exception:   # any failure reading the profile is fail-open: it must never stall a step
            hit = {**(old or {}), "at": time.time() - LIMIT_TTL + 300}   # keep the last snapshot, read again in 5 minutes
            self.store.put("user_limits", {**cache, u["username"]: hit})
            return float("inf")
        self.store.put("user_limits", {**cache, u["username"]: hit})
        return float("inf") if hit[key] is None else hit[key]

    def perms(self, uid, fresh=False):
        """B-126: a fingerprint of the user's roles and Account Payable Manager flag from the profile snapshot, None when never read. fresh re-reads the
        profile first (after a refusal); otherwise it is read again only when the snapshot is older than LIMIT_TTL."""
        u = self.store.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if u is None:
            return None
        self.approval_limit(u, "InvoiceLimit", fresh=fresh)
        snap = (self.store.get("user_limits") or {}).get(u["username"]) or {}
        return json.dumps([snap.get("roles"), snap.get("apm")]) if "roles" in snap else None

    def rotate_user(self, wo, step):
        """After a user-bound failure: drop the step's pinned user into payload `tried` so the next run picks another. False when nobody is left
        (or the kind keeps its tech), and the step then fails for good."""
        if step["kind"] in ("check_in", "check_out"):
            return False
        p = json.loads(self.store.db.execute("SELECT payload FROM steps WHERE id=?", (step["id"],)).fetchone()[0])
        tried = p.get("tried", []) + ([p["user"]] if p.get("user") else [])
        if p.get("user"):
            self.refused(step["kind"], p["user"], note=True)
            self._log_refusal(wo, step, p["user"])
        if not p.get("user") or not [r for r in self.candidates(wo["location"], step["kind"], json.loads(wo["ctx"])) if r["id"] not in tried]:
            return False
        self.store.db.execute("UPDATE steps SET payload=? WHERE id=?", (json.dumps({**{k: v for k, v in p.items() if k != "user"}, "tried": tried}), step["id"]))
        return True

    def _log_refusal(self, wo, step, uid):
        """B-134: keep the refusal for good with the user's roles and the failing call's HTTP status and text from the audit log."""
        db = self.store.db
        u = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
        if u is None:
            return
        snap = (self.store.get("user_limits") or {}).get(u["username"]) or {}
        call = db.execute("SELECT http, detail FROM api_log WHERE sc_wo=? AND user=? AND http>=400 ORDER BY id DESC LIMIT 1", (wo["sc_id"], u["username"])).fetchone()
        db.execute("INSERT INTO refusal_log(at, sc_wo, kind, user_id, username, roles, apm, http, detail) VALUES(?,?,?,?,?,?,?,?,?)",
                   (time.time(), wo["sc_id"], step["kind"], uid, u["username"], json.dumps(snap.get("roles")), int(bool(snap.get("apm"))),
                    call["http"] if call else None, (call["detail"] or "")[:300] if call else None))
        db.commit()

    def refused(self, kind, uid=None, note=False):
        """0.22.3: users a step kind refused in the last REFUSED_DAYS days. note=True records `uid` together with the fingerprint of their
        permissions, read fresh (B-126); otherwise it returns the set of user ids. A refusal holds only while that fingerprint is unchanged, so a
        role fixed in ServiceChannel clears it by itself (the snapshot is re-read at most hourly)."""
        now = time.time()
        mem = {k: (v if isinstance(v, dict) else {"at": v}) for k, v in self.store.get("refused", {}).items() if now - (v["at"] if isinstance(v, dict) else v) < REFUSED_DAYS * 86400}
        if note:
            self.store.put("refused", {**mem, f"{uid}:{kind}": {"at": now, "perm": self.perms(uid, fresh=True)}})
        out = set()
        for k, v in mem.items():
            who, kd = k.split(":", 1)
            if kd == kind and (v.get("perm") is None or self.perms(int(who)) in (None, v["perm"])):
                out.add(int(who))
        return out

    def user_for(self, location, step_kind, wo=None, step=None):
        """Pick a user who can do this action (users.can_do). Provider-side actions are limited to users of the WO's provider
        (ctx provider_id; a WO without one falls back to every capable user only when one provider has them). A check-out reuses the tech who checked in for that
        visit; a second tech on a visit never repeats one already used. Returns (app, (username, password))."""
        ctx = json.loads(wo["ctx"]) if wo else {}
        rows = self.candidates(location, step_kind, ctx)
        u = None
        if step_kind in ("check_in", "check_out"):
            p = json.loads(step["payload"])
            visit, tech = p.get("visit", 1), p.get("tech", 0)
            techs = ctx.get("techs", {})
            if step_kind == "check_out" and f"{visit}.{tech}" in techs:
                u = next((r for r in rows if r["id"] == techs[f"{visit}.{tech}"]), None)
            elif step_kind == "check_out" and tech:
                raise Skip   # the second tech never checked in, so there is nobody to check out
            if u is None and step_kind == "check_in":
                busy = {v for k, v in techs.items() if k.split(".")[0] == str(visit) and k != f"{visit}.{tech}"}   # a retry may re-pick its own slot
                free = [r for r in rows if r["id"] not in busy]
                if not free and tech:
                    raise Skip   # one check-in tech only: this visit stays single-tech
                u = self.rng.choice(free or rows)
                if wo:
                    self.save_ctx(wo, techs={**techs, f"{visit}.{tech}": u["id"]})
        if u is None and step is not None and "id" in step.keys():
            # one user owns a step: pinned on first pick (payload "user"), reused by every call in it and by each retry. Read the DB, the row may be stale
            p = json.loads(self.store.db.execute("SELECT payload FROM steps WHERE id=?", (step["id"],)).fetchone()[0])
            u = next((r for r in rows if r["id"] == p.get("user")), None)
            if u is None:
                fresh = [r for r in rows if r["id"] not in p.get("tried", [])] or rows
                bad = self.refused(step_kind)
                u = self.rng.choice([r for r in fresh if r["id"] not in bad] or fresh)
                self.store.db.execute("UPDATE steps SET payload=? WHERE id=?", (json.dumps({**p, "user": u["id"]}), step["id"]))
                self.store.db.commit()
        u = u or self.rng.choice(rows)
        return self.apps[u["conn_id"]], (u["username"], self.store.dec(u["password"]))

    def location(self, store_id):
        return self.store.db.execute("SELECT * FROM locations WHERE store_id=?", (store_id,)).fetchone()

    def save_ctx(self, wo, **kw):
        # merge into the stored context, not the row the caller holds: preflight may have saved newer values this step
        ctx = {**json.loads(self.store.db.execute("SELECT ctx FROM work_orders WHERE id=?", (wo["id"],)).fetchone()[0]), **kw}
        self.store.db.execute("UPDATE work_orders SET ctx=? WHERE id=?", (json.dumps(ctx), wo["id"]))
        self.store.db.commit()
        return ctx

