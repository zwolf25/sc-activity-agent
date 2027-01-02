"""Errors page and the step and WO actions on it (B-133, split out of app.py)."""
import json
import re
import time
from zoneinfo import ZoneInfo

from fastapi import Form, Request
from fastapi.responses import RedirectResponse

from ..hints import hint
from ..timefmt import fuzzy


def error_groups(rows, tz, stamp):
    """B-79: failed steps with the same kind and the same error text (digits blurred) become one row with a count, the
    first and last due time, the WO ids and a hint for known causes."""
    groups = {}
    for r in rows:
        err = r["error"] or ""
        g = groups.setdefault((r["kind"], re.sub(r"\d{4,}", "#", err)), dict(kind=r["kind"], error=err, rows=[]))
        g["rows"].append(r)
    out = []
    for g in groups.values():
        rs = g["rows"]
        out.append(dict(kind=g["kind"], error=g["error"], count=len(rs), ids=[r["id"] for r in rs], wos=[r["sc_id"] for r in rs],
                        first=stamp(rs[0]["due_at"], tz), last=stamp(rs[-1]["due_at"], tz),
                        waiting=sum(r["waiting"] for r in rs) if "waiting" in rs[0].keys() else 0, hint=hint(g["error"])))
    return sorted(out, key=lambda g: -g["count"])


def register(app, store, db, page, stamp):
    @app.get("/errors")
    def errors(request: Request, q: str = ""):
        rows = db.execute("SELECT s.*, w.sc_id, (SELECT COUNT(*) FROM steps x WHERE x.wo_id=s.wo_id AND x.seq>s.seq AND x.state='pending') waiting "
                          "FROM steps s JOIN work_orders w ON w.id=s.wo_id WHERE s.state='failed' ORDER BY s.due_at").fetchall()
        tz = ZoneInfo(store.get("tz", "America/New_York"))
        refusals = [dict(r, roles=", ".join(str(x) for x in json.loads(r["roles"] or "null") or []) or "none known", when=stamp(r["last"], tz))
                    for r in db.execute("SELECT kind, username, roles, apm, COUNT(*) n, MAX(at) last, MAX(http) http FROM refusal_log "
                                        "GROUP BY kind, username, roles, apm ORDER BY last DESC LIMIT 50")]
        groups = error_groups(rows, tz, stamp)
        create_errors = [dict(e, hint=hint(e["error"]), when=stamp(e["at"], tz)) for e in store.get("create_errors", [])[::-1] if time.time() - e["at"] < 3 * 86400]
        q = q.strip()
        if q:   # fuzzy keyword search over every field shown, on all three tables
            groups = [g for g in groups if fuzzy(q, g["kind"].replace("_", " "), g["error"], g["hint"], " ".join(map(str, g["wos"])), g["first"], g["last"], g["count"])]
            create_errors = [e for e in create_errors if fuzzy(q, e["when"], e["location"], e["error"], e["hint"])]
            refusals = [r for r in refusals if fuzzy(q, r["kind"].replace("_", " "), r["username"], r["roles"], r["when"], r["http"], "Account Payable Manager" if r["apm"] else "")]
        return page(request, "errors", refusals=refusals, groups=groups, create_errors=create_errors, q=q)

    @app.post("/errors/clear-create")
    def clear_create_errors():
        store.put("create_errors", [])
        return RedirectResponse("/errors", status_code=303)

    @app.post("/steps/group/{action}")
    async def group_action(action: str, request: Request):
        ids = [int(i) for i in (await request.form()).getlist("id")]
        if action in ("retry", "skip") and ids:
            marks = ",".join("?" * len(ids))
            if action == "retry":
                db.execute(f"UPDATE steps SET state='pending', attempts=0, due_at=? WHERE state='failed' AND id IN ({marks})", (time.time(), *ids))
            else:
                db.execute(f"UPDATE steps SET state='skipped' WHERE state='failed' AND id IN ({marks})", ids)
            db.commit()
        return RedirectResponse("/errors", 303)

    @app.post("/wos/close")
    async def close_out(request: Request):
        """B-103: stop the agent's plan for WOs a person finished in ServiceChannel. Writes nothing to ServiceChannel."""
        for sc_id in (await request.form()).getlist("wo"):
            w = db.execute("SELECT id FROM work_orders WHERE sc_id=?", (int(sc_id),)).fetchone()
            if w:
                db.execute("UPDATE work_orders SET state='cancelled' WHERE id=?", (w["id"],))
                db.execute("UPDATE steps SET state='skipped' WHERE wo_id=? AND state IN ('pending','failed')", (w["id"],))
        db.commit()
        return RedirectResponse("/errors", 303)

    @app.post("/steps/{sid}/{action}")
    def step_action(sid: int, action: str):
        if action == "retry":
            db.execute("UPDATE steps SET state='pending', attempts=0, due_at=? WHERE id=?", (time.time(), sid))
        elif action == "skip":
            db.execute("UPDATE steps SET state='skipped' WHERE id=?", (sid,))
        db.commit()
        return RedirectResponse("/errors", 303)
