"""0.29.0: close dead plans and free the incident gate (B-131), linked children use creation slots (B-124)."""
import json

from sc_activity_agent import tidy
from sc_activity_agent.engine import add_plan
from sc_activity_agent.store import Store
from test_linked import NOW, setup


def wo(s, sc_id, kinds, states, ctx=None, due=NOW, loc="HQ"):
    plan = [{"kind": k, "due_at": due, "payload": {}} for k in kinds]
    add_plan(s, loc, "DOORS", sc_id, plan, ctx or {}, NOW)
    for i, st in enumerate(states):
        s.db.execute("UPDATE steps SET state=?, done_at=? WHERE seq=? AND wo_id=(SELECT id FROM work_orders WHERE sc_id=?)", (st, due if st == "done" else None, i, sc_id))
    s.db.commit()
    return lambda: s.db.execute("SELECT state FROM work_orders WHERE sc_id=?", (sc_id,)).fetchone()[0]


def test_tidy_closes_only_dead_unfinished_plans(tmp_path):
    s = Store(tmp_path)
    later = NOW + 2 * 86400
    dead = wo(s, 1, ["accept", "check_in"], ["done", "skipped"])   # stage On site, nothing left to run
    paid = wo(s, 2, ["accept", "invoice_pay"], ["done", "done"])   # Closed stage: feeds the Closed tile
    live = wo(s, 3, ["accept", "check_in"], ["done", "pending"])
    assert tidy.tick(s, clock=lambda: NOW + 3600) == []   # idle for less than a day
    s.put("tidy_at", 0)
    out = tidy.tick(s, clock=lambda: later)
    assert (dead(), paid(), live()) == ("closed", "active", "active") and "1 finished" in out[0][1]
    assert tidy.tick(s, clock=lambda: later + 60) == []   # hourly


def test_tidy_closes_out_a_wo_servicechannel_lost_after_three_days(tmp_path):
    s = Store(tmp_path)
    gone = wo(s, 4, ["accept", "check_in"], ["done", "failed"], due=NOW)
    s.db.execute("UPDATE steps SET error='Park: The WO is not found in ServiceChannel (deleted?).' WHERE state='failed'")
    s.db.commit()
    tidy.tick(s, clock=lambda: NOW + 2 * 86400)
    assert gone() == "active"
    s.put("tidy_at", 0)
    tidy.tick(s, clock=lambda: NOW + 4 * 86400)
    assert gone() == "cancelled" and s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0


def test_a_finished_incident_no_longer_blocks_the_next_one_but_a_running_child_does(tmp_path):
    s, app, rt, c = setup(tmp_path, {"followup_incident": 100})
    loc = rt.location("HQ")
    parent = wo(s, 10, ["incident"], ["done"], ctx={"incident": "storefront"})
    child = wo(s, 11, ["accept"], ["pending"], ctx={"parent": 10})
    c.create(loc)
    assert not app.creates()[0]["Description"].startswith("Incident: ")   # a child still runs: the incident is open
    s.db.execute("UPDATE steps SET state='done' WHERE wo_id=(SELECT id FROM work_orders WHERE sc_id=11)")
    s.db.commit()
    c.create(loc)
    assert app.creates()[1]["Description"].startswith("Incident: ")
    assert parent() == "active" and child() == "active"


def test_a_linked_child_takes_the_latest_creation_slot_of_its_location(tmp_path):
    s, app, rt, c = setup(tmp_path)
    n = c.clock()   # slots of today only: one of tomorrow must stay (0.34.0 rolls the week ahead)
    s.put("create_slots", {"day": {}, "due": [{"loc": "HQ", "at": n + 5}, {"loc": "HQ", "at": n + 9}, {"loc": "OTHER", "at": n + 20}, {"loc": "HQ", "at": n + 86400}]})
    c._spend_slot(rt.location("HQ"))
    assert [(x["loc"], x["at"]) for x in s.get("create_slots")["due"]] == [("HQ", n + 5), ("OTHER", n + 20), ("HQ", n + 86400)]
    c._spend_slot(rt.location("HQ")); c._spend_slot(rt.location("HQ"))   # none left: nothing breaks
    assert [x["loc"] for x in s.get("create_slots")["due"]] == ["OTHER", "HQ"]
