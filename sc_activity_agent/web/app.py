"""FastAPI console. Server-rendered Jinja pages and plain forms (post/redirect/get), localhost only."""
import json
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from .. import assets, caps, smoke
from .. import __version__, status, update
from ..client import ScApp
from ..timefmt import clock_text, fuzzy, stamp_dt
from ..hints import hint  # noqa: F401  (tests import it from here)

# what a user can be set to do, by connection side: key, label (users.can_do stores the keys; they match handlers.ACTION values)
CAN_DO = {"subscriber": [("create_wo", "Create WOs"), ("subscriber_note", "Add notes"), ("review", "Review WOs"),
                         ("proposal_decide", "Decide proposals"), ("invoice_decide", "Decide and pay invoices")],
          "provider": [("accept", "Accept WOs"), ("provider_note", "Add notes"), ("check_in", "Check in"), ("check_out", "Check out"),
                       ("proposal_create", "Create proposals"), ("invoice_submit", "Submit invoices")]}

HERE = Path(__file__).parent
NAV = [("dashboard", "Dashboard"), ("behavior", "Behavior"), ("locations", "Locations"), ("connections", "Connections"),
       ("errors", "Errors"), ("settings", "Settings")]
# B-148: Audit log and Cleanup are tabs inside Settings; the URLs stay /audit and /cleanup. Errors keeps its own nav item for the failed-count badge.
SETTINGS_TABS = [("settings", "Work", "/settings"), ("settings_system", "System", "/settings/system"), ("settings_alerts", "Alerts", "/settings/alerts"),
                 ("audit", "Audit log", "/audit"), ("cleanup", "Cleanup", "/cleanup")]
SETTINGS_PAGES = {"settings", "settings_system", "settings_alerts", "audit", "cleanup", "demo_cleanup", "reset", "restore"}
TITLES = {**dict(NAV), "settings": "Work settings", "settings_system": "System settings", "settings_alerts": "Alert settings", "audit": "Audit log", "cleanup": "Cleanup"}


def stamp(t, z):
    """Format an epoch or an ISO-8601 string (as ServiceChannel sends it, UTC with a Z) in zone z, in the one format every page uses (timefmt)."""
    d = datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(z) if isinstance(t, str) else datetime.fromtimestamp(t, z)
    return stamp_dt(d)


def create_app(store, engine=None, rt=None):
    app = FastAPI(title="SC Activity Agent")
    busy = [0]   # requests in flight; only touched on the event loop thread

    @app.middleware("http")
    async def settle_after(request, call_next):
        """B-82: a request thread that leaves a transaction open blocks every writer. Commit it once no request is running."""
        busy[0] += 1
        try:
            return await call_next(request)
        finally:
            busy[0] -= 1
            if not busy[0]:
                store.settle_idle("AnyIO worker thread", "web request")

    def background(fn, *a):
        def go():
            try:
                fn(*a)
            finally:
                store.settle("clean-up thread")
        threading.Thread(target=go, daemon=True).start()
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    tpl = Jinja2Templates(directory=HERE / "templates")
    host = "www" if store.get("env") == "prod" else "sb2"   # B-04: the Subscriber WO view lives on www (Prod) or sb2 (SB2)
    tpl.env.filters["clock"] = clock_text
    tpl.env.globals["wo_url"] = lambda sc_id: f"https://{host}.servicechannel.com/sc/wo/workorders/list?id={sc_id}"
    ARROW = ('<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
             'stroke-linejoin="round" aria-hidden="true"><path d="M5 11l6-6M6 5h5v5"/></svg>')
    tpl.env.globals["wo_link"] = lambda sc_id: Markup(f'<a class="ext" href="{tpl.env.globals["wo_url"](sc_id)}" target="_blank" rel="noopener" '
                                                       f'title="Open in ServiceChannel" aria-label="Open work order {escape(str(sc_id))} in ServiceChannel">{ARROW}</a>')
    class _Db:   # request threads differ; resolve the calling thread's connection on every use
        def __getattr__(self, name):
            return getattr(store.db, name)
    db = _Db()

    def banners():
        """What the base template shows above every page: pause reason, cap hit, network outage, update, asset seeding."""
        tz = ZoneInfo(store.get("tz", "America/New_York"))
        paused = store.get("paused_at") is not None
        why = store.get("pause_why") if paused else None
        seed = {k: v for k, v in store.get("assets_seed", {}).items()
                if v["state"] == "error" or v["state"] in ("running", "cancelling") and time.time() - v["at"] < 1800}
        return dict(paused=paused, pause_why={"by": why["by"], "at": stamp(why["at"], tz)} if why else None,
                    cap_hit=store.get("cap_hit") if paused else None,
                    net_down=stamp(store.get("net_down"), tz) if store.get("net_down") else None,
                    update=update.pending(store), update_busy=bool(update.in_progress(store)),
                    asset_todo=assets.unseeded(store), asset_seed=seed)

    def page(request, name, **ctx):
        failed = db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0]
        base = dict(request=request, nav=NAV, nav_label=TITLES.get(name), here=name, section="settings" if name in SETTINGS_PAGES else name,
                    tabs=SETTINGS_TABS if name in SETTINGS_PAGES else None, tab_on=ctx.get("here", name), env=store.get("env"), version=__version__, failed=failed,
                    port=store.get("port"), twin_port=store.get("twin_port"), setup=setup_checks(), **banners())
        return tpl.TemplateResponse(request, f"{name}.html", {**base, **ctx})

    def missing_actions():
        """Actions nobody can do yet: the agent would stop on them."""
        have = {a for (cd,) in db.execute("SELECT can_do FROM users") for a in json.loads(cd)}
        sides = {r[0] for r in db.execute("SELECT DISTINCT side FROM connections")}
        return [a for side in sides for a, _ in CAN_DO[side] if a not in have]

    def no_tech():
        """Provider connections with no user who can check in."""
        return [c["name"] for c in db.execute("SELECT id,name FROM connections WHERE side='provider'")
                if not db.execute("SELECT 1 FROM users WHERE conn_id=? AND EXISTS (SELECT 1 FROM json_each(can_do) WHERE value='check_in')", (c["id"],)).fetchone()]

    def setup_checks():
        """(label, done, link, help, required). help says what to do when the step is open. A step that is not required
        (it can only be confirmed by the first creation pass) shows on the checklist but does not hold back the Dashboard."""
        n = lambda sql: db.execute(sql).fetchone()[0]
        has = lambda side: n(f"SELECT COUNT(*) FROM connections c WHERE side='{side}' AND EXISTS(SELECT 1 FROM users u WHERE u.conn_id=c.id)") > 0
        dash_rows = list((store.get("dashboard_info") or {}).values()) if isinstance(store.get("dashboard_info"), dict) else []
        no_pid = [r[0] for r in db.execute("SELECT name FROM connections WHERE side='provider' AND provider_id IS NULL")]
        r1 = store.get("rank1", {})
        ranked = any(r1.get(r[0], {}).get("trades") for r in db.execute("SELECT store_id FROM locations WHERE enabled=1"))
        return [("Subscriber connection with a user", has("subscriber"), "/connections",
                 "Add the Subscriber integration app (Client ID and secret) and a Subscriber user. Both come from ServiceChannel; the app must be registered in this environment.", True),
                ("Subscriber ID and dashboard checked", bool(store.get("subscriber_id")) and bool(dash_rows) and all(r["id"] is not None for r in dash_rows), "/connections",
                 "On Connections, enter the numeric Subscriber ID and press Save and check users. The agent draws problems from the issue list of the Subscriber user's own dashboard.", True),
                ("Provider connection with a user", has("provider"), "/connections",
                 "Add a Provider integration app and a Provider user. A Provider that is Rank 1 for a trade at your location receives the Work Orders.", True),
                ("Every Provider has its numeric Provider ID", not no_pid, "/connections",
                 "Delete and re-add " + ", ".join(no_pid) + " with its Provider ID. Without it the agent cannot read the Provider's Rank 1 trades, so it creates nothing." if no_pid else "", True),
                ("At least one enabled location", n("SELECT COUNT(*) FROM locations WHERE enabled=1") > 0, "/locations",
                 "On Locations, add a store ID and keep it enabled.", True),
                ("Every action has a user", not missing_actions(), "/connections",
                 "On Connections, tick every action on at least one user: " + ", ".join(missing_actions()) + "." if missing_actions() else "", True),
                ("Every Provider has a check-in tech", not no_tech(), "/connections",
                 "On Connections, give a user of " + ", ".join(no_tech()) + " the check-in action." if no_tech() else "", True),
                ("Behavior reviewed", bool(store.get("behavior")), "/behavior",
                 "Open Behavior, review the rates and press Save.", True),
                ("A Provider you control is Rank 1 at an enabled location", ranked, "/locations",
                 "Confirmed by the first creation pass. If it stays open: in ServiceChannel Contracts, rank one of your Providers 1 for a trade at the location, or add a location where it is Rank 1, then press 'Re-read contracts' on Locations. Until then every create fails with 'no eligible trade'.", False)]

    def pair_status():
        """Check-in permission per Provider: ok after a successful check-in, blocked after a 403 with error 804 (no pair permission),
        failed after any other refusal (its reason is shown, the pair may be fine), else not tried yet."""
        sub, env = store.get("subscriber_id") or "<Subscriber ID>", "Production" if store.get("env") == "prod" else "SB2"
        out = []
        for c in db.execute("SELECT id,name,provider_id FROM connections WHERE side='provider' ORDER BY id"):
            last = db.execute("SELECT http, detail FROM api_log WHERE role='provider' AND path LIKE '%universalCheckIn' AND user IN "
                              "(SELECT username FROM users WHERE conn_id=?) ORDER BY id DESC LIMIT 1", (c["id"],)).fetchone()
            http, why = (last[0] or 0, last[1] or "") if last else (0, "")
            state = "ok" if 200 <= http < 300 else "blocked" if http == 403 and "804" in why else "failed" if http >= 400 else "pending"
            pid = c["provider_id"] or "<Provider ID>"
            out.append(dict(name=c["name"], state=state, why=why[:200], request=(
                f"Please link Subscriber ID {sub} with Provider ID {pid} ({c['name']}) for API work in {env} and enable XML check-in/out "
                "(and GPS check-in/out if a radius is wanted) for this pair.")))
        return out

    def sub_app(uid=None):
        """(ScApp, (username, password)) for a Subscriber user, or None when no Subscriber user exists."""
        r = db.execute("SELECT u.*, c.client_id, c.client_secret FROM users u JOIN connections c ON c.id=u.conn_id "
                       "WHERE c.side='subscriber' ORDER BY u.id LIMIT 1").fetchone()
        if not r:
            return None
        return ScApp(store.get("env"), r["client_id"], store.dec(r["client_secret"]), store=store, role="subscriber"), \
            (r["username"], store.dec(r["password"]))

    @app.get("/")
    def home(request: Request):
        if not all(c[1] for c in setup_checks() if c[4]):
            return RedirectResponse("/setup", 303)
        return RedirectResponse("/dashboard", 303)

    @app.get("/setup")
    def setup(request: Request):
        chk = store.get("setup_check") or {}
        return page(request, "setup", pairs=pair_status(), check=dict(chk, when=stamp(chk["at"], ZoneInfo(store.get("tz", "America/New_York")))) if chk.get("at") else chk)

    from . import routes_behavior, routes_connections, routes_dashboard, routes_errors
    routes_dashboard.register(app, store, db, page, stamp, pair_status)
    routes_errors.register(app, store, db, page, stamp)
    routes_behavior.register(app, store, page)
    routes_connections.register(app, db, missing_actions, no_tech, page, rt, store)

    @app.get("/audit")
    def audit(request: Request, q: str = "", failed: str = ""):
        rows = db.execute("SELECT l.*, (SELECT label FROM users u WHERE u.username=l.user LIMIT 1) AS label FROM api_log l "
                          "WHERE (?='' OR http>=400 OR http IS NULL OR http=0) ORDER BY id DESC LIMIT ?", (failed, 2000 if q else 200)).fetchall()
        z = ZoneInfo(store.get("tz", "America/New_York"))
        rows = [dict(r, when=stamp(r["ts"], z)) for r in rows]
        if q:   # fuzzy keyword search over every column shown, across the last 2000 calls
            rows = [r for r in rows if fuzzy(q, r["when"], r["role"], r["user"], r["label"], r["sc_wo"], r["action"], r["method"], r["path"], r["http"])][:200]
        return page(request, "audit", rows=rows, q=q, failed=failed)

    @app.get("/stage")
    def stage_list(request: Request, s: str = ""):
        z = ZoneInfo(store.get("tz", "America/New_York"))
        rows = [dict(r, when=stamp(r["next_due"], z) if r["next_due"] else "") for r in status.in_stage(db, s)] if s in status.STAGES else []
        rows = [dict(r, link=status.link_text(json.loads(r["ctx"]))) for r in rows]
        return page(request, "stage", title=s, rows=rows, known=s in status.STAGES)

    @app.post("/smoke")
    def save_smoke(on: str = Form("off"), now: str = Form("")):
        if store.get("env") == "sb2":   # the run creates a real WO: never on Production
            store.put("smoke", {**smoke.settings(store), "on": on == "on" or bool(now), "run_now": bool(now)})
        return RedirectResponse("/settings/system", 303)

    def run_seed(sid):
        from ..cli import build_engine
        cancelled = lambda: store.get("assets_seed", {}).get(sid, {}).get("state") == "cancelling"
        try:
            n = assets.seed_location(store, rt or build_engine(store, with_rt=True)[1], sid, stop=cancelled)
            result = {"state": "cancelled" if cancelled() else "done", "created": n}
        except Exception as e:   # shown in the banner with a Retry button; the log has the traceback
            result = {"state": "error", "error": str(e)[:200]}
        store.put("assets_seed", {**store.get("assets_seed", {}), sid: {**result, "at": time.time()}})   # re-read: Cancel writes here too

    @app.post("/assets/seed/{sid}")
    def assets_seed(sid: str, request: Request):
        """Seed button: the click is the one-time Production approval for this location (assets.approved_locations)."""
        state = store.get("assets_seed", {})
        loc = db.execute("SELECT 1 FROM locations WHERE store_id=? AND enabled=1", (sid,)).fetchone()
        if loc and not (state.get(sid, {}).get("state") in ("running", "cancelling") and time.time() - state[sid]["at"] < 1800):   # a second click must not start a second seeder
            cfg = store.get("assets", {})
            cfg["approved_locations"] = sorted({*cfg.get("approved_locations", []), sid})
            store.put("assets", cfg)
            store.put("assets_seed", {**state, sid: {"state": "running", "at": time.time()}})
            background(run_seed, sid)
        return RedirectResponse(request.headers.get("referer") or "/dashboard", 303)

    @app.post("/assets/cancel/{sid}")
    def assets_cancel(sid: str, request: Request):
        state = store.get("assets_seed", {})
        if state.get(sid, {}).get("state") == "running":
            store.put("assets_seed", {**state, sid: {**state[sid], "state": "cancelling"}})
        return RedirectResponse(request.headers.get("referer") or "/dashboard", 303)

    @app.post("/assets/dismiss")
    def assets_dismiss(request: Request):
        cfg = store.get("assets", {})
        cfg["dismissed"] = sorted({*cfg.get("dismissed", []), *(f"{sid}:{t}" for sid, ts in assets.unseeded(store) for t in ts)})
        store.put("assets", cfg)
        return RedirectResponse(request.headers.get("referer") or "/dashboard", 303)

    @app.post("/update")
    def run_update():
        if update.in_progress(store):   # a second click must not start a second installer
            return RedirectResponse("/updating", 303)
        found = update.check(store, force=True)
        if not found:
            return RedirectResponse("/dashboard", 303)
        store.put("update_status", {"state": "installing", "tag": found["tag"], "from": __version__, "at": time.time(), "notes": found["notes"]})
        subprocess.Popen([sys.executable, "-m", "sc_activity_agent.cli", "--data-dir", str(store.dir), "update", "--yes"],
                         start_new_session=True)
        return RedirectResponse("/updating", 303)

    @app.get("/updating")
    def updating(request: Request):
        st = store.get("update_status") or {}
        return page(request, "updating", st=st, notes=update.notes_blocks(st.get("notes")))

    @app.get("/api/update-status")
    def update_status():
        return {"version": __version__, **(store.get("update_status") or {})}

    @app.post("/test-instance")
    def test_instance():
        """Production instance only: create (first time) and start the SB2 twin in <data dir>-sb2, then go to it."""
        from ..cli import free_port
        from ..launcher import ensure_running, twin_dir
        from ..store import Store
        d = twin_dir(store.dir)
        twin = Store(d)
        if not twin.get("env"):
            twin.put("env", "sb2")
            twin.put("port", 8081)
            twin.put("twin_port", store.get("port"))
        if not ensure_running(d, twin.get("port")):
            return RedirectResponse("/settings/system?msg=The SB2 instance did not start. See agent.log in its data folder.", 303)
        return RedirectResponse(f"http://127.0.0.1:{twin.get('port')}/dashboard", 303)

    @app.post("/pause")
    def pause():
        engine.pause("console") if engine else (store.put("paused_at", time.time()), store.put("pause_why", {"by": "console", "at": time.time()}))
        return RedirectResponse("/dashboard", 303)

    @app.post("/resume")
    def resume():
        engine.resume(store.get("resume_policy", "catch_up")) if engine else store.put("paused_at", None)
        return RedirectResponse("/dashboard", 303)

    @app.post("/caps")
    async def save_caps(request: Request):
        form = await request.form()
        store.put("caps", {k: max(0, int(float(form.get(k) or 0))) for k in caps.DEFAULTS})
        return RedirectResponse("/settings", 303)

    from . import routes_cleanup, routes_locations
    routes_locations.register(app, store, rt, db, page, sub_app, stamp)
    routes_cleanup.register(app, store, rt, db, page, background, stamp)
    from . import routes_demo
    routes_demo.register(app, store, rt, db, page, stamp)

    from . import routes_settings
    routes_settings.register(app, background, db, engine, page, rt, store)

    return app
