"""Dashboard page and its offline-gap notices (B-133, split out of app.py)."""
import json
from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import Form, Query, Request
from fastapi.responses import RedirectResponse

from .. import status
from ..timefmt import fuzzy, stamp_dt
from .attention import chips


def gap_text(g, z):
    """Readable offline notice: local times, how long, and what the agent did about it."""
    a, b = (datetime.fromtimestamp(g[k], z) for k in ("start", "end"))
    mins = max(1, round((g["end"] - g["start"]) / 60))
    span = f"{mins} min" if mins < 120 else f"{mins / 60:.0f} h"
    moved = f"{g['steps']} scheduled steps were moved forward to make up for it." if g["steps"] else "No scheduled steps were affected."
    return f"The agent was not running from {stamp_dt(a)} to {stamp_dt(b)} ({span}), for example while the computer slept or the app was updated. {moved}"


def gap_line(gaps, z):
    """One collapsed line for all unread offline periods: when they were and how many steps moved."""
    g = [x for x in gaps if not x["acked"]]
    if not g:
        return ""
    days = ", ".join(f"{d:%b %d}" for d in (datetime.fromtimestamp(x["start"], z) for x in g[:3])) + (f" and {len(g) - 3} more" if len(g) > 3 else "")
    moved = sum(x["steps"] for x in g)
    return f"{len(g)} offline period{'s' if len(g) > 1 else ''} ({days}): " + (f"{moved} steps moved forward" if moved else "no scheduled steps affected")


def register(app, store, db, page, stamp, pair_status):
    @app.get("/dashboard")
    def dashboard(request: Request, page_no: int = Query(1, alias="page"), hide: str = "", hide_done: str = "", hide_skipped: str = "", f: str = "", w: str = "", q: str = ""):
        # f marks a submitted filter form, so unchecked means off; a plain visit uses the last choice (both hidden at first).
        # `hide` is the one "Hide done and skipped" box; hide_done and hide_skipped still work in old links.
        if f:
            hide_done, hide_skipped = hide_done or hide, hide_skipped or hide
            store.put("dashboard_hide", {"done": bool(hide_done), "skipped": bool(hide_skipped)})
        else:
            saved_hide = store.get("dashboard_hide") or {}
            hide_done, hide_skipped = saved_hide.get("done", True), saved_hide.get("skipped", True)
        tz = store.get("tz", "America/New_York")
        # the choice is remembered, but only for the week it was made in: a new week starts on "this week" again
        mon = status.week_start(tz)
        saved = store.get("dashboard_week") or {}
        if w in ("this", "next"):
            store.put("dashboard_week", {"w": w, "monday": mon.date().isoformat()})
        else:
            w = saved.get("w", "this") if saved.get("monday") == mon.date().isoformat() else "this"
        shown = mon + timedelta(days=7 if w == "next" else 0)
        q = q.strip()
        size = 10
        # a search reads the whole week and filters it here (fuzzy), then pages the matches; without one the database pages
        rows, total, pages, cur = status.week(db, tz, hide_done=bool(hide_done), hide_skipped=bool(hide_skipped), page=1 if q else page_no, size=10 ** 6 if q else size, weeks_ahead=int(w == "next"))
        z = ZoneInfo(tz)
        links = {w["sc_id"]: status.link_text(json.loads(w["ctx"])) for w in db.execute(f"SELECT sc_id, ctx FROM work_orders WHERE sc_id IN ({','.join('?' * len(rows))})", [r["sc_id"] for r in rows])} if rows else {}
        week = [dict(r, link=links.get(r["sc_id"], ""), when=stamp(r["due_at"], z), detail="Trade and issue are picked at creation" if r["kind"] == "create_wo" else status.detail(r["kind"], json.loads(r["payload"]))) for r in rows]
        if q:
            week = [r for r in week if fuzzy(q, r["when"], r["kind"].replace("_", " "), r["sc_id"], r["link"], r["location"], r["detail"], r["state"])]
            total = len(week)
            pages = max(1, -(-total // size))
            cur = min(max(1, page_no), pages)
            week = week[(cur - 1) * size:cur * size]
        hidden = bool(hide_done and hide_skipped)   # only pending and failed steps are left: the Status column adds nothing (a failed one is marked in the Action cell)
        qs = urlencode({"f": 1, **({"hide": 1} if hidden else {}), **({"hide_done": 1} if hide_done and not hidden else {}), **({"hide_skipped": 1} if hide_skipped and not hidden else {}), **({"q": q} if q else {})})
        blocked = [p["name"] for p in pair_status() if p["state"] == "blocked"]
        return page(request, "dashboard", stages=status.by_stage(db), week=week, total=total, pages=pages, cur=cur, w=w, q=q, qs=qs, hidden=hidden, span=f"{shown:%b %d} to {shown + timedelta(days=6):%b %d}", hide_done=bool(hide_done), hide_skipped=bool(hide_skipped),
                    gaps=[dict(g, i=i, text=gap_text(g, z)) for i, g in enumerate(store.get("gaps", [])) if not g["acked"]],
                    blocked=blocked, attention=chips(store, db, blocked, lambda t: stamp(t, z)), gap_line=gap_line(store.get("gaps", []), z))

    @app.post("/attention/dismiss")
    def dismiss_attention(key: str = Form(), sig: str = Form()):
        seen = store.get("attention_seen") or {}
        store.put("attention_seen", {**seen, key: sig})   # shows again as soon as the signature changes
        return RedirectResponse("/dashboard", 303)

    @app.post("/gap/dismiss-all")
    def dismiss_all_gaps():
        store.put("gaps", [dict(g, acked=True) for g in store.get("gaps", [])])
        return RedirectResponse("/dashboard", 303)

    @app.post("/gap/{i}/dismiss")
    def dismiss_gap(i: int):
        gaps = store.get("gaps", [])
        if 0 <= i < len(gaps):
            gaps[i]["acked"] = True   # the shift already happened; dismissing only hides the notice
            store.put("gaps", gaps)
        return RedirectResponse("/dashboard", 303)
