"""B-131: close work orders the agent has nothing left to do for, so stage tiles and the incident gate do not count dead plans."""
import json
import time

from . import status

EVERY, QUIET, GONE = 3600, 86400, 3 * 86400   # run hourly; a plan idle for a day is dead; a WO ServiceChannel does not have for 3 days is gone


def tick(store, clock=time.time):
    """Loop piece. (a) An active WO with steps, none pending or failed, nothing run for a day and not in the Closed stage is closed (its plan ended
    early: a person took over, a step was skipped). (b) A WO whose step was parked as not found in ServiceChannel for 3 days is closed out like the
    Errors page does. Writes nothing to ServiceChannel. Returns log lines."""
    now = clock()
    if now - store.get("tidy_at", 0) < EVERY:
        return []
    store.put("tidy_at", now)
    db, out = store.db, []
    gone = [r[0] for r in db.execute("SELECT DISTINCT w.id FROM work_orders w JOIN steps s ON s.wo_id=w.id WHERE w.state='active' AND s.state='failed' "
                                     "AND s.error LIKE '%not found in ServiceChannel%' AND s.due_at<?", (now - GONE,))]
    for wid in gone:
        db.execute("UPDATE work_orders SET state='cancelled' WHERE id=?", (wid,))
        db.execute("UPDATE steps SET state='skipped' WHERE wo_id=? AND state IN ('pending','failed')", (wid,))
    dead = []
    for w in db.execute("SELECT id FROM work_orders w WHERE state='active' AND EXISTS (SELECT 1 FROM steps s WHERE s.wo_id=w.id) "
                        "AND NOT EXISTS (SELECT 1 FROM steps s WHERE s.wo_id=w.id AND s.state IN ('pending','failed')) "
                        "AND (SELECT MAX(COALESCE(done_at, due_at)) FROM steps s WHERE s.wo_id=w.id)<?", (now - QUIET,)).fetchall():
        done = db.execute("SELECT kind, payload FROM steps WHERE wo_id=? AND state='done' ORDER BY seq", (w["id"],)).fetchall()
        if status.stage([(r["kind"], json.loads(r["payload"])) for r in done]) != "Closed":   # a paid WO stays: it feeds the Closed tile
            dead.append(w["id"])
    for wid in dead:
        db.execute("UPDATE work_orders SET state='closed' WHERE id=?", (wid,))
    db.commit()
    if gone or dead:
        out.append(("tidy", f"closed {len(dead)} finished plan(s), closed out {len(gone)} WO(s) ServiceChannel no longer has"))
    return out
