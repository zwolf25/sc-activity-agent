"""Shared by the step executors."""
import datetime as dt
import json
from zoneinfo import ZoneInfo

from .. import planner

ACTION = {"accept": "accept", "prov_note": "provider_note", "sub_note": "subscriber_note", "review": "review",
          "proposal_create": "proposal_create", "proposal_decide": "proposal_decide", "check_in": "check_in",
          "check_out": "check_out", "invoice_submit": "invoice_submit", "invoice_decide": "invoice_decide",
          "invoice_pay": "invoice_decide",   # the same Subscriber user decides and pays; no new role row for existing instances
          "decline": "accept", "reschedule": "accept", "reassign": "subscriber_note", "cancel": "subscriber_note",   # a provider who can accept can also decline and reschedule
          "create": "create_wo",
          "found": "provider_note", "followup": "create_wo", "incident": "create_wo"}   # B-27: the provider notes a finding; the Subscriber who can create WOs makes the children


from ..client import ScError, Skip  # noqa: F401  (Runtime.user_for raises it; the engine ends the step as done)



def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def answer_refrigerant(rt, wo, action="rt_answer", app=None):
    """Answer the refrigerant prompt "no refrigerant used, no leak" on the WO. Only a Subscriber user may (a Provider gets 804, SB2 2026-11-27).
    Before check-out it keeps the WO out of PENDING REFRIGERANT USE; after, it lets the review and the invoice through (the status text
    stays PENDING until the review, so never read it back as proof)."""
    picked, user = rt.user_for(wo["location"], "sub_note", wo)
    (app or picked).call(user, "PUT", f"/workorders/{wo['sc_id']}/UpdateWorkOrderLeakInspectionInfo", params={"refrigerantWasUsed": "false", "leakWasDetected": "false"},
             body={}, action=action, wo=wo["sc_id"], write=True)


def insert_steps(store, wo_id, after_seq, steps):
    """Add steps right after `after_seq` of a WO, shifting later steps down. steps: [(kind, due_at, payload)]."""
    store.db.execute("UPDATE steps SET seq=seq+? WHERE wo_id=? AND seq>?", (len(steps), wo_id, after_seq))
    for i, (kind, due, payload) in enumerate(steps, 1):
        store.db.execute("INSERT INTO steps(wo_id, seq, kind, due_at, payload) VALUES(?,?,?,?,?)",
                         (wo_id, after_seq + i, kind, due, json.dumps(payload)))
    store.db.commit()


def move_after(rt, wo, after_seq, delta, snap):
    """Move every pending step after `after_seq` later by one shared amount, so their spacing holds. The first one lands in activity hours."""
    rows = rt.store.db.execute("SELECT id, due_at FROM steps WHERE wo_id=? AND seq>? AND state='pending' ORDER BY seq", (wo["id"], after_seq)).fetchall()
    if rows and delta > 0:
        delta = snap(rows[0]["due_at"] + delta) - rows[0]["due_at"]
        for r in rows:
            rt.store.db.execute("UPDATE steps SET due_at=? WHERE id=?", (r["due_at"] + delta, r["id"]))
        rt.store.db.commit()


def next_decision(rt, wo, submitted, key):
    """(due_at, review days) for a Subscriber decision on something submitted at `submitted`. key: the behavior setting with the average."""
    c = {**planner.DEFAULTS, **rt.store.get("behavior", {})}
    k = planner.review_days(rt.rng, c[key])
    return planner.decision_at(submitted, k, c, _tz(rt, wo), rt.rng), k


def roll_hold(rt, step, key):
    """True when the Subscriber puts this decision On Hold at first review (setting `key`, a percentage). Never on the decision after a hold."""
    c = {**planner.DEFAULTS, **rt.store.get("behavior", {})}
    return not json.loads(step["payload"]).get("held") and rt.rng.random() * 100 < c[key]


def defer_held(rt, wo, step, engine, key):
    """A person put the proposal or invoice On Hold: they reviewed it and were not ready to decide. Put this decision back by the hold
    wait (setting `key`, activity days) and decide then, even if it is still on hold. One deferral per decision (`held` in the payload)."""
    p = json.loads(step["payload"])
    if p.get("held"):
        return False
    now = max(engine.clock() if engine else 0, step["due_at"])
    due, k = next_decision(rt, wo, now, key)
    snap = (lambda ts: engine.snap(ts, wo["location"])) if engine else (lambda ts: ts)
    move_after(rt, wo, step["seq"], due - step["due_at"], snap)
    insert_steps(rt.store, wo["id"], step["seq"], [(step["kind"], due, {**p, "held": True, "after_days": k})])
    return True


def hold_decision(rt, wo, step, kind, engine):
    """The review time counts from the real submission. When a retry, a pause or a gap made the submission late, move the planned
    decision (and everything after it) so the Subscriber still takes its planned number of activity days. Old plans have no after_days."""
    row = rt.store.db.execute("SELECT * FROM steps WHERE wo_id=? AND seq>? AND kind=? AND state='pending' ORDER BY seq LIMIT 1",
                              (wo["id"], step["seq"], kind)).fetchone()
    k = row and json.loads(row["payload"]).get("after_days")
    if not k:
        return
    c = {**planner.DEFAULTS, **rt.store.get("behavior", {})}
    z = _tz(rt, wo)
    now = engine.clock()
    due = planner.decision_at(now, k, c, z, rt.rng)
    day = lambda ts: dt.datetime.fromtimestamp(ts, ZoneInfo(z)).date()
    if day(row["due_at"]) < day(due):
        rt.store.db.execute("UPDATE steps SET due_at=? WHERE id=?", (due, row["id"]))
        move_after(rt, wo, row["seq"], due - row["due_at"], lambda ts: engine.snap(ts, wo["location"]))
        rt.store.db.commit()


def _tz(rt, wo):
    r = rt.store.db.execute("SELECT tz FROM locations WHERE store_id=?", (wo["location"],)).fetchone()
    return (r and r["tz"]) or rt.store.get("tz", "America/New_York")


def end_plan(rt, wo):
    """Stop a WO's plan because the WO itself was cancelled outside the agent."""
    rt.store.db.execute("UPDATE work_orders SET state='cancelled' WHERE id=?", (wo["id"],))
    rt.store.db.execute("UPDATE steps SET state='skipped' WHERE wo_id=? AND state IN ('pending','failed')", (wo["id"],))
    rt.store.db.commit()


def sub_status(rt, wo, action, body):
    """PUT a WO status as a Subscriber user. Some users get 921 "Cannot update work order in 'completed' status" where others do not (a permission
    they lack, Prod 2026-12-09: jhef123 refused 64 of 64 No Charge closes and 12 of 20 cancels, ProductTeam none). So try each user that can do
    `sub_note` in turn, a user refused for this action last (`refused`, kept while its permissions are unchanged), and go on after a 921."""
    rows = rt.candidates(wo["location"], "sub_note", json.loads(wo["ctx"]))
    bad = rt.refused(action)
    rows = sorted(rows, key=lambda r: (r["id"] in bad, rt.rng.random()))
    for i, u in enumerate(rows):
        try:
            return rt.apps[u["conn_id"]].call((u["username"], rt.store.dec(u["password"])), "PUT", f"/workorders/{wo['sc_id']}/status",
                                              action=action, wo=wo["sc_id"], write=True, body=body)
        except ScError as e:
            if '"ErrorCode":921' not in str(e.body) or i == len(rows) - 1:
                raise
            rt.refused(action, u["id"], note=True)


def cancel_wo(rt, wo, note="Cancelled by SC Activity Agent cleanup"):
    """Cancel a WO as the Subscriber and stop its plan. SC has no API path to VOID, so use COMPLETED/CANCELED."""
    sub_status(rt, wo, "cancel", {"Status": {"Primary": "COMPLETED", "Extended": "CANCELED"}, "Note": note})
    rt.store.db.execute("UPDATE work_orders SET state='cancelled' WHERE id=?", (wo["id"],))
    rt.store.db.execute("UPDATE steps SET state='skipped' WHERE wo_id=? AND state IN ('pending','failed')", (wo["id"],))
    rt.store.db.commit()
