"""B-15: give a plan to planned-maintenance (PM) work orders held by our providers. Once an hour (setting pm.on, off by default) it
lists active `Source eq 'PM'` WOs at the enabled locations, keeps those held by one of our providers in a trade where Rank 1 is ours, and
plans them with cleanup.finish_plan: accept if still open, check-in, check-out, review, and an invoice only when the WO allows one.
Subscribers cannot create PMs through the API, so these are existing WOs; the window end (ScheduledDate) is not parsed, since the
plan starts now like any other picked-up WO."""
import time

from . import cleanup
from .client import ScError

EVERY, MAX_PER_PASS = 3600, 10
DEFAULTS = {"on": False}


def settings(store):
    return {**DEFAULTS, **store.get("pm", {})}


def tick(store, rt, creator, clock=time.time):
    """Returns engine-style [(key, outcome)]."""
    if not settings(store)["on"] or store.get("paused_at") is not None or clock() - store.get("pm_at", 0) < EVERY:
        return []
    store.put("pm_at", clock())
    protect = cleanup.settings(store)["protect"]
    mine = {r[0] for r in store.db.execute("SELECT sc_id FROM work_orders")}
    ours = {r[0] for r in store.db.execute("SELECT provider_id FROM connections WHERE side='provider' AND provider_id IS NOT NULL")}
    status = " or ".join(f"Status/Primary eq '{s}'" for s in cleanup.ACTIVE)
    out = []
    for loc in store.db.execute("SELECT * FROM locations WHERE enabled=1").fetchall():
        try:
            trades = creator.our_trades(loc)
            app, user = rt.user_for(loc["store_id"], "sub_note")
            rows = cleanup._pages(app, user, f"/odata/locations({loc['db_id']})/workorders",
                                  {"$filter": f"Source eq 'PM' and ({status})", "$orderby": "CreatedDate",
                                   "$select": "Id,Trade", "$expand": "Provider($select=Id)"}, cleanup.MAX)
            for w in rows:
                if len(out) >= MAX_PER_PASS:
                    return out
                if w["Id"] in mine or (w.get("Provider") or {}).get("Id") not in ours or w.get("Trade") not in trades:
                    continue
                wo = app.call(user, "GET", f"/workorders/{w['Id']}", action="pm_check", wo=w["Id"])   # re-read: the list can be stale
                if wo["Status"]["Primary"] not in cleanup.ACTIVE or cleanup._protected(wo.get("Labels"), protect):
                    continue
                cleanup.finish_plan(store, rt, {**wo, "_location": loc["store_id"]}, clock(), accept=wo["Status"]["Primary"] == "OPEN", pm=True)
                out.append((w["Id"], f"PM planned at {loc['store_id']}"))
        except ScError as e:
            out.append((loc["store_id"], f"{str(e)[:120]}"))
            if e.status == 0:   # paused
                break
    return out
