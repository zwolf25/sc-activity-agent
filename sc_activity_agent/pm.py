"""B-15: give a plan to planned-maintenance (PM) work orders held by our providers. Once an hour (setting pm.on, off by default) it
lists active `Source eq 'PM'` WOs at the enabled locations, keeps those held by one of our providers in a trade where Rank 1 is ours, and
plans them with cleanup.finish_plan: accept if still open, check-in, check-out, review, and an invoice only when the WO allows one.
Subscribers cannot create PMs through the API, so these are existing WOs. B-145: a "Service Window:1, Oct 2026 - 30, Oct 2026" line in
the description sets when the visit starts (inside the window, at a random point, in the location's time zone); a window already over
or a description without one starts now. WOs are taken soonest-due first."""
import datetime as dt
import re
import time
from zoneinfo import ZoneInfo

from . import cleanup
from .client import ScError

EVERY, MAX_PER_PASS = 3600, 10
DEFAULTS = {"on": False}
_MON = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_WIN = re.compile(r"Service Window:\s*(\d{1,2}),\s*([A-Za-z]{3,9})\s+(\d{4})\s*-\s*(\d{1,2}),\s*([A-Za-z]{3,9})\s+(\d{4})")


def window(desc, tz):
    """(start, end) epoch seconds of the Service Window text, start at local midnight and end at the end of the last day; None if absent or unreadable."""
    m = _WIN.search(desc or "")
    if not m or m[2][:3].lower() not in _MON or m[5][:3].lower() not in _MON:
        return None
    try:
        z = ZoneInfo(tz)
        a = dt.datetime(int(m[3]), _MON[m[2][:3].lower()], int(m[1]), tzinfo=z)
        b = dt.datetime(int(m[6]), _MON[m[5][:3].lower()], int(m[4]), 23, 59, 59, tzinfo=z)
    except ValueError:   # day 31 in a 30-day month
        return None
    return (a.timestamp(), b.timestamp()) if a <= b else None


def sched_window(sd):
    """(0, end) from a ScheduledDate string (the window's last day at 23:59:59 with the location's offset), for a PM WO with no window text (B-161); None if unreadable."""
    try:
        return (0, dt.datetime.fromisoformat(sd).timestamp())
    except (TypeError, ValueError):
        return None


def start_at(win, now, rng):
    """When the plan begins: now if there is no window or it is over, else a random moment in it (not in its last two days, so the visit, review and invoice fit)."""
    if not win or win[1] <= now:
        return now
    lo = max(now, win[0])
    return lo + rng.random() * (max(lo, win[1] - 2 * 86400) - lo)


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
                                  {"$filter": f"Source eq 'PM' and ({status})", "$orderby": "ScheduledDate",
                                   "$select": "Id,Trade,Description,ScheduledDate", "$expand": "Provider($select=Id)"}, cleanup.MAX)
            for w in rows:
                if len(out) >= MAX_PER_PASS:
                    return out
                if w["Id"] in mine or (w.get("Provider") or {}).get("Id") not in ours or w.get("Trade") not in trades:
                    continue
                wo = app.call(user, "GET", f"/workorders/{w['Id']}", action="pm_check", wo=w["Id"])   # re-read: the list can be stale
                if wo["Status"]["Primary"] not in cleanup.ACTIVE or cleanup._protected(wo.get("Labels"), protect):
                    continue
                win = window(w.get("Description") or wo.get("Description"), loc["tz"] or "America/New_York") or sched_window(w.get("ScheduledDate"))
                begin = start_at(win, clock(), rt.rng)
                cleanup.finish_plan(store, rt, {**wo, "_location": loc["store_id"]}, clock(), accept=wo["Status"]["Primary"] == "OPEN", pm=True, start=begin)
                out.append((w["Id"], f"PM planned at {loc['store_id']}"))
        except ScError as e:
            out.append((loc["store_id"], f"{str(e)[:120]}"))
            if e.status == 0:   # paused
                break
    return out
