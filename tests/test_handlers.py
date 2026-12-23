import datetime as dt
import json
import random

import pytest

from sc_activity_agent import planner
from sc_activity_agent.engine import Engine, add_plan
from sc_activity_agent.client import Park, ScError
from sc_activity_agent.handlers.common import hold_decision
from sc_activity_agent.handlers import Runtime, follow, insert_steps, make_handlers
from sc_activity_agent.store import Store

NOW = 1_761_220_800
CTX = dict(trade="HVAC", issue="Coil", location="HQ-NYC", sched_day="Monday", eta="9:00 AM", eta_end="11:00 AM",
           area="roof", equipment="RTU", amount="$40.00", nte=50)


class FakeApp:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls
        self.pstatus, self.istatus = "Pending", "OPEN"
        self.invoice_numbers = []

    def call(self, user, method, path, params=None, body=None, **kw):
        self.calls.append((self.name, user[0], method, path))
        if path == "/odata/proposals":
            return {"value": [{"Status": {"Primary": self.pstatus}}]}
        if path.startswith("/invoices/") and method == "GET":
            return {"Status": self.istatus}
        if path == "/invoices":
            self.invoice_numbers.append(body["InvoiceNumber"])
            return {"Id": 777}
        if path == "/proposals/CreateProposal":
            return 26954049
        if method == "GET" and path.startswith("/workorders/"):
            return {"Provider": {"Id": 2000078685}, "TradeId": 120881}
        return {}


def after_plan(s):
    """A clock just past the last planned step, read live: a late submission moves its decision (and what follows) later."""
    def clock():
        s.drop("last_tick")   # the jumps forward are not offline gaps
        return s.db.execute("SELECT MAX(due_at) FROM steps").fetchone()[0] + 10
    return clock


def setup(tmp_path):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(1,'subscriber','S','c','x',NULL)")
    s.db.execute("INSERT INTO connections VALUES(2,'provider','P','c','x',2000078685)")
    sub_do = ["subscriber_note", "review", "invoice_decide", "proposal_decide", "create_wo"]
    prov_do = ["accept", "provider_note", "check_in", "check_out", "invoice_submit", "proposal_create"]
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(1,1,'sub_user',?,?)", (s.enc("pw"), json.dumps(sub_do)))
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(2,2,'prov_user',?,?)", (s.enc("pw"), json.dumps(prov_do)))
    s.db.execute("INSERT INTO locations(store_id,lat,lon) VALUES('HQ-NYC',40.7,-73.9)")
    s.db.commit()
    return s


def test_full_plan_uses_subscriber_and_provider_users_correctly(tmp_path):
    s = setup(tmp_path)
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state!='done'").fetchone()[0] == 0
    sub_paths = {c[3].split("/")[-1] if "workorders" in c[3] else c[3] for c in calls if c[0] == "sub"}
    assert all(c[1] == "sub_user" for c in calls if c[0] == "sub") and all(c[1] == "prov_user" for c in calls if c[0] == "prov")
    assert {"accept", "universalCheckIn", "universalCheckOut"} <= {c[3].split("/")[-1] for c in calls if c[0] == "prov"}
    assert any(c[3].endswith("/approve") and c[0] == "sub" for c in calls)
    assert json.loads(s.db.execute("SELECT ctx FROM work_orders").fetchone()[0])["invoice_id"] == 777


def test_missing_role_mapping_fails_step_not_crash(tmp_path):
    s = setup(tmp_path)
    s.db.execute("UPDATE users SET can_do='[]' WHERE id=2")
    s.db.commit()
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7)
    assert e.tick() == [(1, "retry")]
    assert "no user is set to accept" in s.db.execute("SELECT error FROM steps WHERE id=1").fetchone()[0]


def test_cancel_wo_sets_completed_canceled_and_stops_plan(tmp_path):
    s = setup(tmp_path)
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    add_plan(s, "HQ-NYC", "HVAC", 5001, planner.build_plan(random.Random(4), NOW, {}), CTX, NOW)
    from sc_activity_agent.handlers import cancel_wo
    cancel_wo(rt, s.db.execute("SELECT * FROM work_orders").fetchone())
    assert calls == [("sub", "sub_user", "PUT", "/workorders/5001/status")]
    assert s.db.execute("SELECT state FROM work_orders").fetchone()[0] == "cancelled"
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='pending'").fetchone()[0] == 0


def test_check_in_permission_error_names_the_cause():
    import pytest

    from sc_activity_agent.client import ScError
    from sc_activity_agent.handlers import make_handlers

    class Boom:
        def call(self, *a, **k):
            raise ScError(403, '{"ErrorCode":804}', "/x")

    class Rt:
        def user_for(self, *a):
            return Boom(), ("u", "p")

        def location(self, _):
            return {"lat": 1, "lon": 2}
    h = make_handlers(Rt())
    wo = {"sc_id": 5, "location": "HQ"}
    with pytest.raises(ScError, match="permission for this Subscriber and Provider"):
        h["check_in"](None, wo, {"kind": "check_in", "due_at": 1_761_566_400})


def test_proposal_is_created_by_provider_and_linked_then_approved_by_subscriber(tmp_path):
    s = setup(tmp_path)
    s.db.commit()
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 100, "proposal_approval": 100})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state!='done'").fetchone()[0] == 0
    assert ("prov", "prov_user", "POST", "/proposals/CreateProposal") in calls
    assert ("sub", "sub_user", "PUT", "/proposals/26954049/assignWO") in calls
    assert ("sub", "sub_user", "PUT", "/proposals/26954049/approve") in calls


def _proposal_plan(tmp_path, pstatus, approval):
    s = setup(tmp_path)
    s.db.commit()
    calls = []
    sub = FakeApp("sub", calls)
    sub.pstatus = pstatus
    rt = Runtime(s, {1: sub, 2: FakeApp("prov", calls)}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 100, "proposal_approval": approval})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    t = [plan[-1]["due_at"] + 10 ** 6]
    e = Engine(s, make_handlers(rt), clock=lambda: t[0], per_tick=50)
    for _ in range(len(plan) + 40):
        s.drop("last_tick")   # the jumps forward are not offline gaps
        e.tick()
        t[0] += 10 ** 6   # clear any retry backoff and any review wait
    return s, calls


def test_user_already_approved_proposal_plan_continues_without_new_calls(tmp_path):
    s, calls = _proposal_plan(tmp_path, "Approved", 100)
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state NOT IN ('done')").fetchone()[0] == 0
    assert not any(c[3].endswith("/assignWO") or c[3].endswith("/approve") and "proposals" in c[3] for c in calls)


def test_user_rejected_planned_approval_adds_revised_proposal_and_never_overturns(tmp_path):
    s, calls = _proposal_plan(tmp_path, "Rejected", 100)
    kinds = [r["kind"] for r in s.db.execute("SELECT kind FROM steps ORDER BY seq")]
    assert kinds.count("proposal_create") > 1   # revised proposals were added
    assert not any(c[3].endswith("/approve") and "proposals" in c[3] for c in calls)
    assert s.db.execute("SELECT 1 FROM steps WHERE error LIKE '%needs attention%'").fetchone()   # stops after 3 rejections


def test_invoice_already_decided_by_user_is_not_overturned(tmp_path):
    s = setup(tmp_path)
    calls = []
    sub = FakeApp("sub", calls)
    sub.istatus = "REJECTED"
    rt = Runtime(s, {1: sub, 2: FakeApp("prov", calls)}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    assert not any(c[3].endswith("/approve") and "invoices" in c[3] for c in calls)
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state!='done'").fetchone()[0] == 0


class RefusingApp(FakeApp):
    """Refuses every write with 400 and reports the WO as the user left it."""
    def __init__(self, name, calls, status):
        super().__init__(name, calls)
        self.status = status

    def call(self, user, method, path, params=None, body=None, **kw):
        if method == "GET" and path.startswith("/workorders/"):
            return {"Status": self.status}
        if method != "GET":
            from sc_activity_agent.client import ScError
            raise ScError(400, "refused", path)
        return super().call(user, method, path, params, body, **kw)


def _run_refused(tmp_path, status):
    s = setup(tmp_path)
    calls = []
    rt = Runtime(s, {1: RefusingApp("sub", calls, status), 2: RefusingApp("prov", calls, status)}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    return s


def test_user_cancelled_wo_ends_the_plan_quietly(tmp_path):
    s = _run_refused(tmp_path, {"Primary": "COMPLETED", "Extended": "CANCELED"})
    assert s.db.execute("SELECT state FROM work_orders").fetchone()[0] == "cancelled"
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0


def test_user_completed_wo_skips_field_steps(tmp_path):
    s = _run_refused(tmp_path, {"Primary": "COMPLETED", "Extended": "CONFIRMED"})
    done = [r[0] for r in s.db.execute("SELECT kind FROM steps WHERE state='done'")]
    assert "accept" in done and "check_in" in done and "review" in done


def test_resubmitted_invoice_gets_a_new_number(tmp_path):
    s = setup(tmp_path)
    prov = FakeApp("prov", [])
    rt = Runtime(s, {1: FakeApp("sub", []), 2: prov}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0, "invoice_approval": 0, "followup_found": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    assert prov.invoice_numbers == ["INV-5001-1", "INV-5001-2"]


def test_approved_invoice_is_paid_once_and_paid_or_rejected_is_left_alone(tmp_path):
    for status, expect in (("APPROVED", 1), ("PAID", 0), ("REJECTED", 0)):
        s = setup(tmp_path / status)
        calls = []
        sub = FakeApp("sub", calls)
        sub.istatus = status
        rt = Runtime(s, {1: sub, 2: FakeApp("prov", calls)}, random.Random(1))
        plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0})
        add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
        s.db.execute("UPDATE work_orders SET ctx=json_set(ctx,'$.invoice_id',777)")
        s.db.commit()
        e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
        for _ in range(len(plan) + 3):
            e.tick()
        assert sum(c[3] == "/invoices/777/Payment" for c in calls) == expect


def test_payment_is_never_dated_before_the_invoice_date(tmp_path):
    from types import SimpleNamespace
    s = setup(tmp_path)
    seen = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path == "/invoices/777" and method == "GET":
                return {"Status": "APPROVED", "InvoiceTotal": 50.0, "InvoiceDate": "2026-11-02T00:00:00-05:00"}   # posted 8 PM ET, dated the next UTC day
            if path == "/invoices/777/Payment":
                seen.append(body)
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    wo = _wo(s, invoice_id=777)
    due = dt.datetime(2026, 11, 2, 1, 0, tzinfo=dt.UTC).timestamp()   # 9 PM ET on 2026-11-01
    make_handlers(rt)["invoice_pay"](SimpleNamespace(clock=lambda: due), wo, {"kind": "invoice_pay", "due_at": due, "payload": "{}"})
    assert seen[0]["PaymentDate"] == "2026-11-02T05:00:00Z"


def _wo(s, **ctx):
    s.db.execute("INSERT INTO work_orders(sc_id,location,state,created_at,ctx) VALUES(9,'HQ-NYC','active',0,?)", (json.dumps({**CTX, **ctx}),))
    s.db.commit()
    return s.db.execute("SELECT * FROM work_orders WHERE sc_id=9").fetchone()


def _tech(s, uid, conn, can=("check_in", "check_out")):
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(?,?,?,?,?)", (uid, conn, f"t{uid}", s.enc("pw"), json.dumps(list(can))))
    s.db.commit()


def step(kind, **p):
    return {"kind": kind, "payload": json.dumps(p), "due_at": NOW}


def test_provider_steps_only_use_users_of_the_wos_provider(tmp_path):
    from sc_activity_agent.client import ScError
    s = setup(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(3,'provider','P2','c','x',555)")
    _tech(s, 3, 3)
    rt = Runtime(s, {1: 1, 2: 2, 3: 3}, random.Random(1))
    wo = _wo(s, provider_id=555)
    assert {rt.user_for("HQ-NYC", "check_in", wo, step("check_in", visit=1))[1][0] for _ in range(1)} == {"t3"}
    with pytest.raises(ScError, match="provider 999"):
        rt.user_for("HQ-NYC", "accept", _wo_with(s, 999), step("accept"))


def test_wo_without_provider_id_is_refused_when_two_providers_could_take_it(tmp_path):
    from sc_activity_agent.client import ScError
    s = setup(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(3,'provider','P2','c','x',555)")
    _tech(s, 3, 3, can=("accept",))
    s.db.execute("UPDATE users SET can_do=? WHERE conn_id=2", (json.dumps(["accept"]),))
    s.db.commit()
    rt = Runtime(s, {1: 1, 2: 2, 3: 3}, random.Random(1))
    with pytest.raises(ScError, match="refusing to guess"):
        rt.user_for("HQ-NYC", "accept", _wo(s), step("accept"))


class LimitApp(FakeApp):
    """Answers the profile read with the InvoiceLimit this app's user holds."""
    def __init__(self, limit, calls):
        super().__init__("sub", calls)
        self.limit = limit

    def call(self, user, method, path, params=None, body=None, **kw):
        if path == "/users/current/profile":
            self.calls.append(("profile", user[0]))
            return {"UserProfile": {"Limits": {"InvoiceLimit": {"Amount": self.limit}, "ProposalLimit": {"Amount": self.limit}}}}
        return super().call(user, method, path, params, body, **kw)


def test_invoice_decide_only_picks_users_whose_invoice_limit_covers_the_invoice(tmp_path):
    from sc_activity_agent.client import ScError
    s = setup(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(3,'subscriber','S2','c','x',NULL)")
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(3,3,'rich_user',?,?)", (s.enc("pw"), json.dumps(["invoice_decide"])))
    s.db.commit()
    calls = []
    rt = Runtime(s, {1: LimitApp(0, calls), 2: FakeApp("prov", calls), 3: LimitApp(100000, calls)}, random.Random(1))
    wo = _wo(s, amount="$1,234.56")
    picked = {rt.user_for("HQ-NYC", "invoice_decide", wo)[1][0] for _ in range(20)}
    assert picked == {"rich_user"}
    assert [c for c in calls if c[0] == "profile"] == [("profile", "sub_user"), ("profile", "rich_user")]   # read once each, then cached
    assert rt.user_for("HQ-NYC", "review", wo)[1][0] in {"sub_user", "rich_user"}   # other actions are not limit-gated
    rt = Runtime(s, {1: LimitApp(0, []), 2: FakeApp("prov", []), 3: LimitApp(10, [])}, random.Random(1))
    s.put("user_limits", {})
    with pytest.raises(ScError, match="no user can approve a \\$1,234.56 invoice"):
        rt.user_for("HQ-NYC", "invoice_decide", wo)
    s.put("user_limits", {})
    s.db.execute("UPDATE users SET can_do=? WHERE id IN (1,3)", (json.dumps(["proposal_decide"]),))
    with pytest.raises(ScError, match="no user can approve a \\$1,234.56 proposal"):   # the same filter on ProposalLimit
        rt.user_for("HQ-NYC", "proposal_decide", wo)


def _wo_with(s, pid):
    s.db.execute("UPDATE work_orders SET ctx=? WHERE sc_id=9", (json.dumps({**CTX, "provider_id": pid}),))
    s.db.commit()
    return s.db.execute("SELECT * FROM work_orders WHERE sc_id=9").fetchone()


def test_check_out_reuses_the_check_in_tech_and_second_tech_differs(tmp_path):
    s = setup(tmp_path)
    for uid in (3, 4):
        _tech(s, uid, 2)
    rt = Runtime(s, {1: 1, 2: 2}, random.Random(3))
    for _ in range(20):   # pick is random, so repeat until the same-tech rule is the only thing that explains the result
        s.db.execute("DELETE FROM work_orders")
        wo = _wo(s, provider_id=2000078685)
        a = rt.user_for("HQ-NYC", "check_in", wo, step("check_in", visit=1))[1][0]
        wo = s.db.execute("SELECT * FROM work_orders").fetchone()
        b = rt.user_for("HQ-NYC", "check_in", wo, step("check_in", visit=1, tech=1))[1][0]
        wo = s.db.execute("SELECT * FROM work_orders").fetchone()
        assert a != b
        assert rt.user_for("HQ-NYC", "check_out", wo, step("check_out", visit=1))[1][0] == a
        assert rt.user_for("HQ-NYC", "check_out", wo, step("check_out", visit=1, tech=1))[1][0] == b


def test_second_tech_is_skipped_when_the_provider_has_one_tech(tmp_path):
    from sc_activity_agent.handlers import Skip
    s = setup(tmp_path)
    s.db.execute("UPDATE users SET can_do='[\"accept\",\"check_in\",\"check_out\"]' WHERE id=2")
    rt = Runtime(s, {1: 1, 2: 2}, random.Random(1))
    wo = _wo(s, provider_id=2000078685)
    rt.user_for("HQ-NYC", "check_in", wo, step("check_in", visit=1))
    wo = s.db.execute("SELECT * FROM work_orders").fetchone()
    with pytest.raises(Skip):
        rt.user_for("HQ-NYC", "check_in", wo, step("check_in", visit=1, tech=1))
    with pytest.raises(Skip):
        rt.user_for("HQ-NYC", "check_out", wo, step("check_out", visit=1, tech=1))


def test_a_second_tech_step_with_nobody_to_run_it_ends_done_not_failed(tmp_path):
    s = setup(tmp_path)
    s.db.execute("UPDATE users SET can_do='[\"accept\",\"check_in\",\"check_out\"]' WHERE id=2")
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    wo = _wo(s, provider_id=2000078685, techs={"1.0": 2})
    insert_steps(s, wo["id"], 0, [(k, NOW, {"visit": 1, "tech": 1, "situation": "onsite"}) for k in ("check_in", "check_out")])
    e = Engine(s, make_handlers(rt), clock=lambda: NOW + 10, per_tick=50)
    e.tick(); e.tick()   # one step per WO per tick. The user pick raises Skip in the live-WO read before the write; the engine ends the step done
    rows = s.db.execute("SELECT state, error FROM steps WHERE wo_id=?", (wo["id"],)).fetchall()
    assert [r["state"] for r in rows] == ["done", "done"] and not any(r["error"] for r in rows) and not calls


def test_an_exception_with_no_message_still_leaves_an_error_text():
    from sc_activity_agent.client import describe
    assert describe(KeyError()) == "KeyError" and describe(ValueError("x")) == "ValueError: x"


def test_first_tech_out_of_a_crew_visit_does_not_complete_the_wo(tmp_path):
    s = setup(tmp_path)
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    h = make_handlers(rt)
    out = lambda wo: h["check_out"](None, wo, {"kind": "check_out", "due_at": 1_761_566_400,
                                               "payload": json.dumps({"visit": 1, "final": True, "situation": "complete", "partial": True})})
    bodies = []
    rt.apps[2].call = lambda user, method, path, params=None, body=None, **kw: bodies.append(body) or {}
    out(_wo(s, provider_id=2000078685, techs={"1.0": 2}))
    assert bodies[-1]["PrimaryStatus"] == "Completed"   # no second tech checked in: nobody else to wait for
    s.db.execute("DELETE FROM work_orders")
    out(_wo(s, provider_id=2000078685, techs={"1.0": 2, "1.1": 2}))
    assert bodies[-1]["PrimaryStatus"] == "PartsOnOrder"


def test_watch_ends_the_plan_of_a_wo_cancelled_by_a_user(tmp_path):
    from sc_activity_agent.handlers import watch
    s = setup(tmp_path)
    plan = planner.build_plan(random.Random(4), NOW, {})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, {**CTX}, NOW)
    add_plan(s, "HQ-NYC", "HVAC", 5002, plan, {**CTX}, NOW)

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                return {"Status": {"Primary": "COMPLETED", "Extended": "CANCELED" if path.endswith("5002") else "OPEN"}}
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    assert watch(s, rt, lambda: 10000) == []   # one WO per pass: 5001 first, still open
    assert watch(s, rt, lambda: 10100) == []   # throttled: not again within the hour
    assert watch(s, rt, lambda: 14000) == [(5002, "cancelled by a user: plan ended")]
    assert s.db.execute("SELECT state FROM work_orders WHERE sc_id=5002").fetchone()[0] == "cancelled"
    assert s.db.execute("SELECT state FROM work_orders WHERE sc_id=5001").fetchone()[0] == "active"
    s.put("status_check", False)
    assert watch(s, rt, lambda: 10 ** 6) == []   # the Settings toggle turns it off


def test_watch_moves_on_from_a_wo_that_cannot_be_read(tmp_path):
    from sc_activity_agent.client import ScError
    from sc_activity_agent.handlers import watch
    s = setup(tmp_path)
    plan = planner.build_plan(random.Random(4), NOW, {})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, {**CTX}, NOW)
    add_plan(s, "HQ-NYC", "HVAC", 5002, plan, {**CTX}, NOW)
    read = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                read.append(path)
                if path.endswith("5001"):
                    raise ScError(404, "Work order is not found!", path)
                return {"Status": {"Primary": "OPEN"}}
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    watch(s, rt, lambda: 10000)
    watch(s, rt, lambda: 14000)
    assert read == ["/workorders/5001", "/workorders/5002"]   # a deleted WO must not take every pass


def _preflight_app(status):
    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                self.calls.append((self.name, user[0], method, path))
                return {"Status": status}
            return super().call(user, method, path, params, body, **kw)
    return App


def test_preflight_ends_the_plan_before_any_write_on_a_cancelled_wo(tmp_path):
    s = setup(tmp_path)
    calls = []
    App = _preflight_app({"Primary": "COMPLETED", "Extended": "CANCELED"})
    rt = Runtime(s, {1: App("sub", calls), 2: App("prov", calls)}, random.Random(1))
    add_plan(s, "HQ-NYC", "HVAC", 5001, planner.build_plan(random.Random(4), NOW, {}), {**CTX}, NOW)
    Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7, per_tick=50).tick()
    assert {c[2] for c in calls} == {"GET"}   # no write was attempted
    assert s.db.execute("SELECT state FROM work_orders WHERE sc_id=5001").fetchone()[0] == "cancelled"


def test_preflight_skips_field_steps_on_a_wo_a_user_completed_but_still_reviews(tmp_path):
    s = setup(tmp_path)
    calls = []
    App = _preflight_app({"Primary": "COMPLETED", "Extended": "COMPLETED"})
    rt = Runtime(s, {1: App("sub", calls), 2: App("prov", calls)}, random.Random(1))
    h = make_handlers(rt)
    wo = _wo(s)
    h["check_in"](None, wo, step("check_in", visit=1))
    assert [c for c in calls if c[2] != "GET"] == []
    h["review"](None, wo, step("review", situation="review"))
    assert any(c[2] != "GET" for c in calls)


def test_decline_reschedule_and_cancel_steps_call_the_right_endpoints(tmp_path):
    s = setup(tmp_path)
    s.db.execute("UPDATE locations SET tz='America/New_York'")
    s.db.commit()
    seen = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method != "GET":
                seen.append((method, path, params, body))
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    h = make_handlers(rt)
    wo = _wo(s)
    h["decline"](None, wo, step("decline", reason=1))
    h["reschedule"](None, wo, step("reschedule", to=NOW + 2 * 86400, from_ts=NOW, reason=12))
    h["cancel"](None, wo, step("cancel", situation="declined"))
    assert seen[0] == ("PUT", "/workorders/9/decline", None, {"DeclineReasonId": 1})   # no Note: it fails with 501
    m, path, params, body = seen[1]
    assert (m, path, params) == ("PUT", "/workorders/9/scheduledate", {"rescheduleReasonCode": 12}) and body["Value"].startswith("2025-10-25T")
    assert seen[2][1] == "/workorders/9/status" and seen[2][3]["Status"]["Extended"] == "CANCELED"
    assert s.db.execute("SELECT state FROM work_orders WHERE sc_id=9").fetchone()[0] == "cancelled"


def _reassign_setup(tmp_path, contract):
    s = setup(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(3,'provider','P2','c','x',2000000677)")
    _tech(s, 3, 3, can=("accept", "check_in"))
    s.db.execute("UPDATE locations SET db_id=11, tz='America/New_York'")
    s.db.execute("INSERT INTO work_orders(sc_id,location,trade,state,created_at,ctx) VALUES(9,'HQ-NYC','DOORS','active',0,?)",
                 (json.dumps({**CTX, "provider_id": 2000078685}),))
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(1,0,'reassign',0,'{\"reason\":3}')")
    s.db.commit()
    seen = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            seen.append((method, path, params, body))
            if path == "/contracts":
                return {"Contracts": [{"Id": 1}] if contract and params["providerId"] == 2000000677 else []}
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", []), 3: App("prov2", [])}, random.Random(1))
    wo = s.db.execute("SELECT * FROM work_orders").fetchone()
    return s, rt, wo, seen


def test_reassign_moves_the_wo_to_a_provider_with_a_contract_and_plans_its_work(tmp_path):
    s, rt, wo, seen = _reassign_setup(tmp_path, contract=True)
    make_handlers(rt)["reassign"](None, wo, {"id": 1, "seq": 0, "kind": "reassign", "payload": '{"reason":3}'})
    assert ("PUT", "/workorders/9/reassign", None, {"ProviderId": 2000000677, "ReasonId": 3}) in seen
    assert ("GET", "/contracts", {"locationDbId": 11, "providerId": 2000000677, "trade": "DOORS"}, None) in seen
    assert json.loads(s.db.execute("SELECT ctx FROM work_orders").fetchone()[0])["provider_id"] == 2000000677
    kinds = [r[0] for r in s.db.execute("SELECT kind FROM steps ORDER BY seq")]
    assert kinds[0] == "reassign" and kinds[1] == "accept" and "cancel" not in kinds


def test_reassign_never_targets_the_current_provider_even_when_ctx_lacks_it(tmp_path):
    s, rt, wo, seen = _reassign_setup(tmp_path, contract=True)
    s.db.execute("UPDATE work_orders SET ctx=?", (json.dumps(CTX),))
    s.db.commit()
    wo = s.db.execute("SELECT * FROM work_orders").fetchone()
    make_handlers(rt)["reassign"](None, wo, {"id": 1, "seq": 0, "kind": "reassign", "payload": '{"reason":3}'})
    assert not any(c[1] == "/contracts" and c[2]["providerId"] == 2000078685 for c in seen)


def test_reassign_with_no_contract_elsewhere_cancels_like_a_plain_decline(tmp_path):
    s, rt, wo, seen = _reassign_setup(tmp_path, contract=False)
    make_handlers(rt)["reassign"](None, wo, {"id": 1, "seq": 0, "kind": "reassign", "payload": '{"reason":3}'})
    assert not any(c[0] == "PUT" for c in seen)
    assert [r[0] for r in s.db.execute("SELECT kind FROM steps ORDER BY seq")] == ["reassign", "cancel"]


def test_reassign_retries_on_a_server_error_instead_of_cancelling(tmp_path):
    from sc_activity_agent.client import ScError
    s, rt, wo, seen = _reassign_setup(tmp_path, contract=True)

    class Down(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path == "/contracts":
                raise ScError(500, "boom", path)
            return super().call(user, method, path, params, body, **kw)
    rt.apps[1] = Down("sub", [])
    with pytest.raises(ScError):
        make_handlers(rt)["reassign"](None, wo, {"id": 1, "seq": 0, "kind": "reassign", "payload": '{"reason":3}'})
    assert [r[0] for r in s.db.execute("SELECT kind FROM steps ORDER BY seq")] == ["reassign"]


def test_reassign_skips_the_old_plans_pending_steps_and_a_no_show_cancels_with_its_own_note(tmp_path):
    for contract in (True, False):
        (tmp_path / str(contract)).mkdir()
        s, rt, wo, seen = _reassign_setup(tmp_path / str(contract), contract=contract)
        s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(1,1,'check_out',99,'{}')")
        s.db.commit()
        make_handlers(rt)["reassign"](None, wo, {"id": 1, "seq": 0, "kind": "reassign", "payload": '{"reason":3,"cancel":"noshow_cancel"}'})
        old = s.db.execute("SELECT state FROM steps WHERE kind='check_out' AND due_at=99").fetchone()[0]
        assert old == "skipped"
        cancels = [json.loads(r[0]) for r in s.db.execute("SELECT payload FROM steps WHERE kind='cancel'")]
        assert cancels == ([] if contract else [{"situation": "noshow_cancel"}])


def _row(s):
    return s.db.execute("SELECT * FROM work_orders WHERE sc_id=5001").fetchone()


def _live_app(**live):
    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                self.calls.append((self.name, user[0], method, path))
                return {"Status": {"Primary": "OPEN"}, **live}
            return super().call(user, method, path, params, body, **kw)
    return App


def _follow_setup(tmp_path, **live):
    s = setup(tmp_path)
    calls = []
    App = _live_app(**live)
    rt = Runtime(s, {1: App("sub", calls), 2: App("prov", calls)}, random.Random(1))
    add_plan(s, "HQ-NYC", "HVAC", 5001, planner.build_plan(random.Random(4), NOW, {}), {**CTX}, NOW)
    return s, rt


def test_preflight_follows_a_later_scheduled_date_and_a_new_nte_and_priority(tmp_path):
    s, rt = _follow_setup(tmp_path, ScheduledDate="2026-11-05T15:00:00Z", Nte=900.0, Priority="High")
    wo = _row(s)
    rt.save_ctx(wo, sched=dt.datetime(2026, 11, 3, 15, tzinfo=dt.UTC).timestamp())   # the date the plan was built on
    wo = _row(s)
    first = s.db.execute("SELECT id, seq, due_at FROM steps WHERE wo_id=? ORDER BY seq", (wo["id"],)).fetchall()
    h = make_handlers(rt)
    h["accept"](None, wo, s.db.execute("SELECT * FROM steps WHERE id=?", (first[0]["id"],)).fetchone())
    after = s.db.execute("SELECT due_at FROM steps WHERE wo_id=? ORDER BY seq", (wo["id"],)).fetchall()
    assert after[0]["due_at"] == first[0]["due_at"]   # the running step and the ones before it stay put
    ci = next(i for i, f in enumerate(first) if f["seq"] == s.db.execute("SELECT seq FROM steps WHERE kind='check_in'").fetchone()[0])
    assert [a["due_at"] for a in after[:ci]] == [f["due_at"] for f in first[:ci]]   # the accept and early notes stay on time
    assert all(a["due_at"] >= f["due_at"] + 2 * 86400 for a, f in zip(after[ci:], first[ci:]))   # the visit and all after it follow the new date
    ctx = json.loads(_row(s)["ctx"])
    assert (ctx["nte"], ctx["priority"]) == (900.0, "High")
    assert ctx["sched"] == dt.datetime(2026, 11, 5, 15, tzinfo=dt.UTC).timestamp()


def test_preflight_parks_the_plan_on_a_status_or_provider_it_does_not_know(tmp_path):
    s, rt = _follow_setup(tmp_path, Status={"Primary": "VOID"})
    out = Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7, per_tick=50).tick()
    assert out[0][1] == "failed"   # no retries: straight to the Errors page
    assert "Skip the step" in s.db.execute("SELECT error FROM steps WHERE id=?", (out[0][0],)).fetchone()[0]
    rt.save_ctx(_row(s), provider_id=1)
    with pytest.raises(Park):
        follow(rt, _row(s), s.db.execute("SELECT * FROM steps").fetchone(), {"Provider": {"Id": 777}})


def test_preflight_answers_the_refrigerant_prompt_as_the_subscriber_and_lets_the_step_run(tmp_path):
    s, rt = _follow_setup(tmp_path, Status={"Primary": "COMPLETED", "Extended": "PENDING REFRIGERANT USE"})
    calls = rt.apps[1].calls
    out = Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7, per_tick=50).tick()
    assert out and all(o[1] != "failed" for o in out)
    answers = [c for c in calls if c[3].endswith("/UpdateWorkOrderLeakInspectionInfo")]
    assert answers and {c[0] for c in answers} == {"sub"}   # the Provider is refused with 804


def test_a_step_that_still_fails_on_the_refrigerant_hold_fails_at_once(tmp_path):
    s, rt = _follow_setup(tmp_path, Status={"Primary": "COMPLETED", "Extended": "PENDING REFRIGERANT USE"})
    for app in rt.apps.values():
        base = app.call

        def call(user, method, path, params=None, body=None, _b=base, **kw):
            if path.endswith("/notes") or path.endswith("/accept"):
                raise ScError(400, '{"ErrorCode":940,"ErrorMessage":"The RefrigerantWasUsed option should be set"} REFRIGERANT', path)
            return _b(user, method, path, params, body, **kw)
        app.call = call
    e = Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7, per_tick=50)
    out = e.tick() + e.tick()   # the accept is moot on a COMPLETED WO; the next step (a note) hits the hold
    assert [o[1] for o in out] == ["done", "failed"]


@pytest.mark.parametrize("trade,asset", [("HVAC", None), ("PLUMBING", {"UsesRefrigerant": 1})])
def test_final_check_out_answers_the_refrigerant_prompt_first(tmp_path, trade, asset):
    answers = []
    s = setup(tmp_path)
    s.db.execute("UPDATE locations SET subscriber_id=5 WHERE store_id='HQ-NYC'")
    wo = _wo(s, provider_id=2000078685, techs={"1.0": 2})
    s.db.execute("UPDATE work_orders SET trade=? WHERE id=?", (trade, wo["id"]))
    s.db.commit()
    wo = s.db.execute("SELECT * FROM work_orders WHERE id=?", (wo["id"],)).fetchone()
    order = []

    def prov(user, method, path, params=None, body=None, **kw):
        order.append(path)
        return {"Status": {"Primary": "IN PROGRESS"}, "Provider": {"Id": 2000078685}, "Asset": asset} if path == "/workorders/9" else {}

    def sub(user, method, path, params=None, body=None, **kw):
        order.append(path)
        answers.append((method, params))
        return None
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    rt.apps[2].call, rt.apps[1].call = prov, sub
    make_handlers(rt)["check_out"](None, wo, {"kind": "check_out", "due_at": NOW, "payload": json.dumps({"visit": 1, "final": True, "situation": "complete"})})
    assert answers == [("PUT", {"refrigerantWasUsed": "false", "leakWasDetected": "false"})]
    assert order.index("/workorders/9/UpdateWorkOrderLeakInspectionInfo") < order.index("/workorders/9/universalCheckOut")


def test_check_out_without_a_refrigerant_asset_sends_no_answer(tmp_path):
    s, wo, sent = _checkout(tmp_path, on=False)
    assert not [x for x in sent if "LeakInspection" in x[1]]


def test_a_wo_a_person_moved_to_another_provider_parks_at_once_not_after_retries(tmp_path):
    s = setup(tmp_path)
    calls = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if self.name == "prov" and path.startswith("/workorders/"):
                raise ScError(404, '{"ErrorCodes":[502],"ErrorCode":502,"ErrorMessage":"Work order is not found!"}', path)
            if method == "GET" and path.startswith("/workorders/"):
                return {"Provider": {"Id": 2098493150, "Name": "IRINA TECH"}}
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", calls), 2: App("prov", calls)}, random.Random(1))
    add_plan(s, "HQ-NYC", "HVAC", 5001, planner.build_plan(random.Random(4), NOW, {}), {**CTX, "provider_id": 2000078685}, NOW)
    out = Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7, per_tick=50).tick()
    err = s.db.execute("SELECT error FROM steps WHERE id=?", (out[0][0],)).fetchone()[0]
    assert out[0][1] == "failed" and "IRINA TECH" in err and "Close out" in err, err


def test_a_wo_gone_for_the_subscriber_too_parks_as_not_found(tmp_path):
    s = setup(tmp_path)

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                raise ScError(404, '{"ErrorCodes":[502],"ErrorCode":502}', path)
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    add_plan(s, "HQ-NYC", "HVAC", 5001, planner.build_plan(random.Random(4), NOW, {}), {**CTX, "provider_id": 2000078685}, NOW)
    out = Engine(s, make_handlers(rt), clock=lambda: NOW + 10 ** 7, per_tick=50).tick()
    assert out[0][1] == "failed" and "not found in ServiceChannel" in s.db.execute("SELECT error FROM steps WHERE id=?", (out[0][0],)).fetchone()[0]


def test_a_check_in_waits_for_its_new_time_when_a_user_moved_the_date_later(tmp_path):
    s, rt = _follow_setup(tmp_path, ScheduledDate="2026-11-05T15:00:00Z")
    rt.save_ctx(_row(s), sched=dt.datetime(2026, 11, 3, 15, tzinfo=dt.UTC).timestamp())
    ci = s.db.execute("SELECT * FROM steps WHERE kind='check_in'").fetchone()
    s.db.execute("UPDATE steps SET state='done' WHERE seq<?", (ci["seq"],))
    out = Engine(s, make_handlers(rt), clock=lambda: ci["due_at"] + 1, per_tick=50).tick()
    now = s.db.execute("SELECT state, due_at, attempts FROM steps WHERE id=?", (ci["id"],)).fetchone()
    assert (now["state"], now["attempts"]) == ("pending", 0) and now["due_at"] >= ci["due_at"] + 2 * 86400


def _invoice_app(inv, bodies):
    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path == "/invoices" and method == "POST":
                bodies.append(body)
                return {"Id": 777}
            if path.startswith("/invoices/") and method == "GET":
                return inv
            return super().call(user, method, path, params, body, **kw)
    return App


def _invoice_wo(tmp_path, inv=None, nte=500.0, **plan_cfg):
    s = setup(tmp_path)
    bodies, calls = [], []
    App = _invoice_app(inv or {"Status": "OPEN"}, bodies)
    rt = Runtime(s, {1: App("sub", calls), 2: App("prov", calls)}, random.Random(1))
    add_plan(s, "HQ-NYC", "HVAC", 5001, planner.build_plan(random.Random(4), NOW, plan_cfg), {**CTX, "nte": nte}, NOW)
    wo = _row(s)
    s.db.execute("UPDATE steps SET state='done', done_at=due_at WHERE wo_id=? AND kind NOT LIKE 'invoice%'", (wo["id"],))
    s.db.commit()
    return s, rt, wo, bodies


def test_plan_with_a_flawed_first_invoice_rejects_it_then_resubmits_clean():
    steps = planner.build_plan(random.Random(4), NOW, {"invoice_rate_flaw": 100})
    inv = [x for x in steps if x["kind"].startswith("invoice_") and x["kind"] != "invoice_pay"]
    assert [(x["kind"], x["payload"].get("flaw"), x["payload"].get("approve")) for x in inv] == [
        ("invoice_submit", "rate", None), ("invoice_decide", "rate", False), ("invoice_submit", None, None), ("invoice_decide", None, True)]


def test_invoice_lines_bill_the_hours_on_site_and_a_flawed_one_bills_more_but_stays_under_the_nte(tmp_path):
    s, rt, wo, bodies = _invoice_wo(tmp_path)
    h = make_handlers(rt)
    h["invoice_submit"](None, wo, {**step("invoice_submit", situation="invoice"), "due_at": NOW, "seq": 99})
    h["invoice_submit"](None, _row(s), {**step("invoice_submit", flaw="hours"), "due_at": NOW, "seq": 99})
    clean, flawed = bodies
    for b in bodies:
        assert b["InvoiceTotal"] <= 500.0 and b["Labors"][0]["Amount"] == round(b["Labors"][0]["Hours"] * b["Labors"][0]["HourlyRate"], 2)
        assert b["InvoiceTotal"] == round(b["InvoiceAmountsDetails"]["LaborAmount"] + b["InvoiceAmountsDetails"]["MaterialAmount"], 2)
    assert flawed["Labors"][0]["Hours"] > clean["Labors"][0]["Hours"] * 1.25 + 0.5
    assert flawed["InvoiceNumber"] != clean["InvoiceNumber"]


def test_an_invoice_the_api_flags_is_rejected_even_when_the_plan_meant_to_approve_and_gets_a_resubmission(tmp_path):
    s, rt, wo, _ = _invoice_wo(tmp_path, inv={"Status": "OPEN", "WithMismatchedRates": True, "Labors": [{"Hours": 1, "AgreedRate": 80.0}]})
    rt.save_ctx(wo, invoice_id=777)
    s.db.execute("UPDATE steps SET kind='invoice_decide', payload='{\"approve\": true}' WHERE kind='invoice_decide' AND seq=(SELECT MIN(seq) FROM steps WHERE kind='invoice_decide')")
    dec = s.db.execute("SELECT * FROM steps WHERE kind='invoice_decide' ORDER BY seq").fetchone()
    calls = rt.apps[1].calls
    make_handlers(rt)["invoice_decide"](None, _row(s), dec)
    assert [c for c in calls if c[2] == "PUT"][-1][3].endswith("/reject")
    after = [r[0] for r in s.db.execute("SELECT kind FROM steps WHERE wo_id=? AND seq>? ORDER BY seq", (dec["wo_id"], dec["seq"]))]
    assert after[:2] == ["invoice_submit", "invoice_decide"]   # the provider resubmits and the Subscriber decides again


def test_a_wo_with_a_zero_nte_closes_as_no_charge_instead_of_invoicing(tmp_path):
    s, rt, wo, bodies = _invoice_wo(tmp_path)
    puts = []

    class App(rt.apps[1].__class__):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path.startswith("/workorders/") and method == "GET":
                return {"Nte": 0.0, "Status": {"Primary": "COMPLETED", "Extended": "CONFIRMED"}}
            if method == "PUT":
                puts.append(body)
                return {}
            return super().call(user, method, path, params, body, **kw)
    rt.apps[1], rt.apps[2] = App("sub", []), App("prov", [])
    sub = s.db.execute("SELECT * FROM steps WHERE kind='invoice_submit' ORDER BY seq").fetchone()
    make_handlers(rt)["invoice_submit"](None, wo, sub)
    assert bodies == [] and puts[-1]["Status"] == {"Primary": "COMPLETED", "Extended": "NO CHARGE"}
    assert s.db.execute("SELECT state FROM work_orders WHERE id=?", (wo["id"],)).fetchone()[0] == "closed"
    assert s.db.execute("SELECT count(*) FROM steps WHERE wo_id=? AND state='pending'", (wo["id"],)).fetchone()[0] == 0


def test_no_charge_tries_the_next_subscriber_user_when_one_gets_921_and_remembers_it(tmp_path):
    s, rt, wo, bodies = _invoice_wo(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) SELECT 9,conn_id,'sub2',password,can_do FROM users WHERE id=1")
    s.db.commit()
    rt.refused("no_charge", 9, note=True)   # sub2 goes last, so sub_user (which gets 921) is tried first
    who = []

    class App(rt.apps[1].__class__):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path.startswith("/workorders/") and method == "GET":
                return {"Nte": 0.0, "Status": {"Primary": "COMPLETED", "Extended": "CONFIRMED"}}
            if method == "PUT":
                who.append(user[0])
                if user[0] == "sub_user":
                    raise ScError(400, '{"ErrorCodes":[921],"ErrorCode":921,"ErrorMessage":"Cannot update work order in \'completed\' status."}', path)
                return {}
            return super().call(user, method, path, params, body, **kw)
    rt.apps[1], rt.apps[2] = App("sub", []), App("prov", [])
    sub = s.db.execute("SELECT * FROM steps WHERE kind='invoice_submit' ORDER BY seq").fetchone()
    make_handlers(rt)["invoice_submit"](None, wo, sub)
    assert who == ["sub_user", "sub2"] and 1 in rt.refused("no_charge") and s.db.execute("SELECT state FROM work_orders WHERE id=?", (wo["id"],)).fetchone()[0] == "closed"


def test_cancel_tries_the_next_subscriber_user_after_a_921(tmp_path):
    s = setup(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) SELECT 9,conn_id,'sub2',password,can_do FROM users WHERE id=1")
    s.db.commit()
    who = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            who.append(user[0])
            if user[0] == "sub_user":
                raise ScError(400, '{"ErrorCodes":[921],"ErrorCode":921,"ErrorMessage":"Cannot update work order in \'completed\' status."}', path)
            return {}
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    rt.refused("cancel", 9, note=True)   # sub2 goes last, so sub_user is tried first
    wo = _wo(s, provider_id=2000078685)
    from sc_activity_agent.handlers import cancel_wo
    cancel_wo(rt, wo)
    assert who[-2:] == ["sub_user", "sub2"] and s.db.execute("SELECT state FROM work_orders WHERE id=?", (wo["id"],)).fetchone()[0] == "cancelled"
    assert 1 in rt.refused("cancel")


class _ProfileApp:
    """Answers GET /users/current/profile with `roles`; `down` makes it fail like a flaky ServiceChannel."""
    def __init__(self, roles):
        self.roles, self.down, self.reads = roles, False, 0

    def call(self, user, method, path, *a, **kw):
        self.reads += 1
        if self.down:
            raise ScError(500, "{}", path)
        return {"UserProfile": {"Roles": self.roles, "AccountPayableManager": False, "Limits": {"InvoiceLimit": {"Amount": 1000.0}, "ProposalLimit": {"Amount": 2500.0}}}}


def test_b126_a_refusal_holds_only_while_the_users_permissions_are_unchanged(tmp_path, monkeypatch):
    s = setup(tmp_path)
    app = _ProfileApp([])
    rt = Runtime(s, {1: app, 2: app}, random.Random(1))
    rt.refused("no_charge", 1, note=True)   # the refusal re-reads the profile and keeps the fingerprint with it
    snap = s.get("user_limits")["sub_user"]
    assert snap["roles"] == [] and snap["apm"] is False and rt.refused("no_charge") == {1}
    app.roles = [4, 9]   # an admin gave the user roles in ServiceChannel
    assert rt.refused("no_charge") == {1}   # the snapshot is still fresh, nothing re-read yet
    cache = s.get("user_limits"); cache["sub_user"]["at"] = 0; s.put("user_limits", cache)   # an hour on
    assert rt.refused("no_charge") == set()   # roles changed, so the refusal no longer holds
    assert s.get("user_limits")["sub_user"]["roles"] == [4, 9]


def test_b126_an_unreadable_profile_never_blocks_and_keeps_the_last_snapshot(tmp_path):
    s = setup(tmp_path)
    app = _ProfileApp([7])
    rt = Runtime(s, {1: app, 2: app}, random.Random(1))
    rt.refused("review", 1, note=True)
    app.down = True
    rt.refused("review", 1, note=True)   # the refusal is recorded even though the recheck failed
    assert rt.refused("review") == {1} and s.get("user_limits")["sub_user"]["roles"] == [7]
    reads = app.reads
    rt.refused("review"); rt.refused("review")
    assert app.reads == reads   # the failure is cached for minutes, not read again at every pick


def test_b126_a_refusal_saved_by_an_older_version_still_reads(tmp_path):
    s = setup(tmp_path)
    s.put("refused", {"1:review": __import__("time").time()})   # 0.22.3 to 0.27.1 stored a bare timestamp
    rt = Runtime(s, {1: _ProfileApp([]), 2: _ProfileApp([])}, random.Random(1))
    assert rt.refused("review") == {1}


CHECKLIST = {"CheckListDetails": [{"Id": 7, "Questions": [
    {"Id": 1, "QuestionType": 0, "PictureFlag": 0, "CheckListQuestionOptions": []},
    {"Id": 2, "QuestionType": 1, "PictureFlag": 0, "CheckListQuestionOptions": [{"Id": 21, "IsConditionalFollowUp": True}, {"Id": 22, "IsConditionalFollowUp": False}]},
    {"Id": 3, "QuestionType": 2, "PictureFlag": 0, "CheckListQuestionOptions": []},
    {"Id": 4, "QuestionType": 4, "PictureFlag": 0, "CheckListQuestionOptions": []},
    {"Id": 5, "QuestionType": 2, "PictureFlag": 2, "CheckListQuestionOptions": []},
    {"Id": 6, "QuestionType": 0, "PictureFlag": 0, "DisplayForEachAsset": True, "AnswerRequired": True, "CheckListQuestionOptions": []}]}]}


def _checkout(tmp_path, on=True, defs=CHECKLIST, after=False, profile=None, **ctx):
    s = setup(tmp_path)
    s.put("checklists", {"on": on})
    s.put("behavior", {"photo_after": 100 if after else 0})
    s.db.execute("UPDATE locations SET subscriber_id=5 WHERE store_id='HQ-NYC'")
    wo = _wo(s, provider_id=2000078685, techs={"1.0": 2}, **ctx)
    s.db.execute("UPDATE work_orders SET trade='HVAC' WHERE id=?", (wo["id"],))
    s.db.commit()
    wo = s.db.execute("SELECT * FROM work_orders WHERE id=?", (wo["id"],)).fetchone()
    sent = []

    def call(user, method, path, params=None, body=None, **kw):
        if path != "/workorders/9":   # the live read before each write is not under test
            sent.append((method, path, params, kw.get("parts")))
        if path == "/workorders/9":
            return {"Status": {"Primary": "IN PROGRESS"}, "Provider": {"Id": 2000078685}}
        if path == "/workorders/9/notes":
            return {"id": 77}
        if path == "/users/current/profile":
            return {"UserProfile": {"UserId": 1, "AuthUserId": 4242}} if profile is None else profile
        return defs if path == "/checklists/detail" else {}
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    rt.apps[2].call = call
    make_handlers(rt)["check_out"](None, wo, {"kind": "check_out", "due_at": NOW, "payload": json.dumps({"visit": 1, "final": True, "situation": "complete"})})
    return s, wo, sent


def test_a_per_asset_checklist_is_skipped_whole(tmp_path):   # B-22: the flag is on the checklist, as ServiceChannel sends it (SB2 list 2380)
    per_asset = {"CheckListDetails": [{"Id": 2380, "DisplayForEachAsset": True, "Questions": [CHECKLIST["CheckListDetails"][0]["Questions"][0]]}]}
    _, _, sent = _checkout(tmp_path, defs=per_asset)
    assert not [x for x in sent if x[1] == "/checklists/CheckListResponse"] and sent[-1][1].endswith("/universalCheckOut")


def test_checklist_questions_are_answered_once_per_visit_before_check_out(tmp_path):
    s, wo, sent = _checkout(tmp_path)
    assert sent[0][1] == "/checklists/detail" and sent[0][2] == {"tradeName": "HVAC", "storeId": "HQ-NYC", "subscriberId": 5}
    assert sent[-1][1].endswith("/universalCheckOut")
    posts = [x for x in sent if x[1] == "/checklists/CheckListResponse"]
    reqs = [json.loads(x[3][0][3]) for x in posts]
    assert [r["CheckListQuestionID"] for r in reqs] == [1, 2, 3, 4, 5]   # the per-asset question is skipped
    assert reqs[0]["Answer"] == "on" and reqs[1]["CheckListQuestionOptionID"] == 22 and "Answer" not in reqs[1]   # never a follow-up option
    assert all(r["Attempt"] == 1 and r["EntityID"] == 9 and r["ProviderID"] == 2000078685 for r in reqs)
    assert all(r["AuthUserID"] == 4242 and "TechnicianID" not in r for r in reqs)   # the answering user's own id, read from the profile
    assert [x[1] for x in sent].count("/users/current/profile") == 1
    assert s.db.execute("SELECT sc_user_id FROM users WHERE username='prov_user'").fetchone()[0] == 4242   # kept, so the profile is read once
    log = s.db.execute("SELECT detail FROM api_log WHERE action='checklist_required_open'").fetchone()
    assert log and "[6]" in log["detail"]   # the required per-asset question the agent cannot answer is traced
    assert [len(x[3]) for x in posts] == [1, 1, 1, 1, 2] and posts[4][3][1][2] == "image/jpeg"   # only the picture question carries a file
    ctx = json.loads(s.db.execute("SELECT ctx FROM work_orders WHERE id=?", (wo["id"],)).fetchone()[0])
    assert ctx["checklists"] == [1] and ctx["photo_set"]


def test_checklist_answers_stop_after_the_first_checklist_not_active_error(tmp_path):
    from sc_activity_agent.client import ScError
    s = setup(tmp_path / "x")
    posts = []

    def call(user, method, path, params=None, body=None, **kw):
        if path == "/checklists/detail":
            return CHECKLIST
        if path == "/checklists/CheckListResponse":
            posts.append(1)
            raise ScError(400, '{"ErrorCodes":[503],"ErrorCode":503,"ErrorMessage":"The active checklist ... is not found."}', path)
        if path == "/workorders/9":
            return {"Status": {"Primary": "IN PROGRESS"}, "Provider": {"Id": 2000078685}}
        return {"UserProfile": {"AuthUserId": 4242}} if path == "/users/current/profile" else {}
    s.put("checklists", {"on": True})
    s.db.execute("UPDATE locations SET subscriber_id=5 WHERE store_id='HQ-NYC'")
    wo = _wo(s, provider_id=2000078685, techs={"1.0": 2})
    wo = s.db.execute("SELECT * FROM work_orders WHERE id=?", (wo["id"],)).fetchone()
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    rt.apps[2].call = call
    make_handlers(rt)["check_out"](None, wo, {"kind": "check_out", "due_at": NOW, "payload": json.dumps({"visit": 1, "final": True, "situation": "complete"})})
    assert len(posts) == 1   # the other questions of the same checklist would all get the same 503


def test_checklist_answers_go_on_after_a_question_a_person_already_answered(tmp_path):
    from sc_activity_agent.client import ScError
    s = setup(tmp_path / "x")
    posts = []

    def call(user, method, path, params=None, body=None, **kw):
        if path == "/checklists/detail":
            return CHECKLIST
        if path == "/checklists/CheckListResponse":
            posts.append(1)
            if len(posts) == 2:   # a person answered this one first (SB2 2026-12-02: 503 "already been answered for this attempt number")
                raise ScError(400, '{"ErrorCodes":[503],"ErrorCode":503,"ErrorMessage":"The question has already been answered for this attempt number. QuestionId: 1"}', path)
        if path == "/workorders/9":
            return {"Status": {"Primary": "IN PROGRESS"}, "Provider": {"Id": 2000078685}}
        return {"UserProfile": {"AuthUserId": 4242}} if path == "/users/current/profile" else {}
    s.put("checklists", {"on": True})
    s.db.execute("UPDATE locations SET subscriber_id=5 WHERE store_id='HQ-NYC'")
    wo = _wo(s, provider_id=2000078685, techs={"1.0": 2})
    wo = s.db.execute("SELECT * FROM work_orders WHERE id=?", (wo["id"],)).fetchone()
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    rt.apps[2].call = call
    make_handlers(rt)["check_out"](None, wo, {"kind": "check_out", "due_at": NOW, "payload": json.dumps({"visit": 1, "final": True, "situation": "complete"})})
    assert len(posts) > 2   # the refused question did not stop the others


def test_answers_fall_back_to_technician_one_when_the_profile_has_no_user_id(tmp_path):
    s, wo, sent = _checkout(tmp_path, profile={"Name": "x"})
    reqs = [json.loads(x[3][0][3]) for x in sent if x[1] == "/checklists/CheckListResponse"]
    assert reqs and all(r["TechnicianID"] == 1 and "AuthUserID" not in r for r in reqs)


def test_checklists_are_not_answered_when_off_or_already_done_or_absent(tmp_path):
    assert [x[1] for x in _checkout(tmp_path / "a", on=False)[2]] == ["/workorders/9/universalCheckOut"]
    assert [x[1] for x in _checkout(tmp_path / "b", checklists=[1])[2]] == ["/workorders/9/universalCheckOut"]
    none = _checkout(tmp_path / "c", defs={"CheckListDetails": []})[2]
    assert [x[1] for x in none] == ["/checklists/detail", "/workorders/9/universalCheckOut"]


def test_after_photo_goes_on_a_closing_note_after_the_final_check_out(tmp_path):
    s, wo, sent = _checkout(tmp_path / "a", on=False, after=True, photo_set="hvac-condensate-pan")
    assert [x[1] for x in sent] == ["/workorders/9/universalCheckOut", "/workorders/9/notes", "/workorders/9/notes/77/attachments"]
    parts = sent[2][3]
    assert json.loads(parts[0][3])[0]["Description"] == "Photo after the work" and parts[1][1] == "hvac-condensate-pan_after.jpg"
    assert [x[1] for x in _checkout(tmp_path / "b", on=False)[2]] == ["/workorders/9/universalCheckOut"]


def _review(tmp_path, behavior, live=None, payload="{}"):
    from types import SimpleNamespace
    s = setup(tmp_path)
    s.put("behavior", behavior)
    s.db.execute("UPDATE locations SET db_id=11, subscriber_id=22")
    seen = []

    class App(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            seen.append((method, path, body))
            if method == "GET" and path == "/workorders/9":
                return {"Status": live or {"Primary": "COMPLETED", "Extended": "PENDING CONFIRMATION"}}
            return super().call(user, method, path, params, body, **kw)
    rt = Runtime(s, {1: App("sub", []), 2: App("prov", [])}, random.Random(1))
    wo = _wo(s)
    for seq, kind in enumerate(["check_in", "check_out", "review", "invoice_submit"], 1):
        s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,?,?,?,?)", (wo["id"], seq, kind, 1000 + seq, json.dumps({"visit": 1})))
    s.db.commit()
    st = {"kind": "review", "seq": 3, "due_at": NOW, "payload": payload}
    make_handlers(rt)["review"](SimpleNamespace(snap=lambda t, loc=None: t), wo, st)
    return s, wo, seen


def test_unsatisfactory_review_posts_feedback_and_plans_a_return(tmp_path):
    s, wo, seen = _review(tmp_path, {"star_rating": 100, "rework": 100})
    m, path, body = seen[-1]
    assert (m, path) == ("POST", "/feedbacks/workorders/9")
    assert body["Answer"] == "unsatisfactory" and body["StarScore"] in (1, 2) and body["Comment"] and (body["LocationId"], body["SubscriberId"]) == (11, 22)
    rows = s.db.execute("SELECT kind FROM steps WHERE wo_id=? ORDER BY seq", (wo["id"],)).fetchall()
    assert [r[0] for r in rows] == ["check_in", "check_out", "review", "prov_note", "check_in", "check_out", "review", "invoice_submit"]
    from sc_activity_agent.status import stage
    assert stage([("check_out", {"final": True}), ("review", json.loads(s.db.execute("SELECT payload FROM steps WHERE wo_id=? AND seq=3", (wo["id"],)).fetchone()[0]))]) == "Unsatisfactory"


def test_second_rework_round_and_a_proposal_first_return_visit(tmp_path):   # B-65
    kinds = lambda s, wo: [r[0] for r in s.db.execute("SELECT kind FROM steps WHERE wo_id=? ORDER BY seq", (wo["id"],))]
    rated = {"star_rating": 100, "rework": 100, "rework_again": 100}
    s, wo, seen = _review(tmp_path / "a", rated, payload='{"round": 2}')   # round 2 reworks again, and the next review is round 3
    assert seen[-1][2]["Answer"] == "unsatisfactory" and kinds(s, wo).count("check_in") == 2
    assert json.loads(s.db.execute("SELECT payload FROM steps WHERE wo_id=? AND kind='review' AND seq=7", (wo["id"],)).fetchone()[0])["round"] == 3
    _, _, seen = _review(tmp_path / "b", {**rated, "rework_again": 0}, payload='{"round": 2}')   # default: one rework round only
    assert seen[-1][2]["Answer"] == "satisfactory"
    _, _, seen = _review(tmp_path / "c", rated, payload='{"round": 3}')   # never a third
    assert seen[-1][2]["Answer"] == "satisfactory"
    s, wo, _ = _review(tmp_path / "d", {**rated, "rework_proposal": 100, "proposal_review_days": 2})
    assert kinds(s, wo)[3:8] == ["proposal_create", "proposal_decide", "prov_note", "check_in", "check_out"]
    due = {r[0]: r[1] for r in s.db.execute("SELECT kind, due_at FROM steps WHERE wo_id=? AND seq>3", (wo["id"],))}
    assert due["check_in"] > due["proposal_decide"] > due["proposal_create"]
    s, wo, _ = _review(tmp_path / "e", rated)
    assert "proposal_create" not in kinds(s, wo)


def test_rated_review_confirms_with_stars_and_defaults_stay_plain(tmp_path):
    _, _, seen = _review(tmp_path, {"star_rating": 100})
    assert seen[-1][1] == "/feedbacks/workorders/9" and seen[-1][2]["Answer"] == "satisfactory" and seen[-1][2]["StarScore"] >= 3
    _, _, seen = _review(tmp_path / "c", {"rework": 100})   # rework only splits rated reviews
    assert seen[-1][:2] == ("PUT", "/workorders/9/status")
    _, _, seen = _review(tmp_path / "b", {})
    assert seen[-1][:2] == ("PUT", "/workorders/9/status")


def test_rated_review_leaves_a_wo_a_user_already_confirmed_and_parks_one_it_cannot_rate(tmp_path):
    _, _, seen = _review(tmp_path, {"star_rating": 100}, live={"Primary": "COMPLETED", "Extended": "CONFIRMED"})
    assert not any(c[0] == "POST" for c in seen)
    with pytest.raises(Park):
        _review(tmp_path / "b", {"star_rating": 100}, live={"Primary": "IN PROGRESS", "Extended": "UNSATISFACTORY"})


def test_steps_inserted_during_a_tick_run_before_the_steps_that_followed(tmp_path):
    s = setup(tmp_path)
    wo = _wo(s)
    for seq, kind in enumerate(["review", "invoice_submit"], 1):
        s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,?,?,?,?)", (wo["id"], seq, kind, 100, "{}"))
    s.db.commit()
    ran = []

    def review(engine, w, st):
        ran.append("review")
        from sc_activity_agent.handlers import insert_steps
        insert_steps(s, w["id"], st["seq"], [("check_in", 100, {})])   # as rework does: later steps move down

    Engine(s, {"review": review, "check_in": lambda e, w, st: ran.append("check_in"), "invoice_submit": lambda e, w, st: ran.append("invoice")},
           clock=lambda: 200, per_tick=10).tick()
    assert ran == ["review"]   # the invoice waits for the inserted check-in; before the fix its stale seq let it run first


def test_steps_blocked_behind_a_failed_step_do_not_starve_other_wos(tmp_path):
    s = setup(tmp_path)
    for i in (1, 2):
        s.db.execute("INSERT INTO work_orders(sc_id,location,state,created_at,ctx) VALUES(?,'HQ-NYC','active',0,'{}')", (i,))
    stuck, live = (r[0] for r in s.db.execute("SELECT id FROM work_orders ORDER BY id"))
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload,state) VALUES(?,1,'accept',10,'{}','failed')", (stuck,))
    for seq in (2, 3, 4):
        s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,?,'prov_note',?,'{}')", (stuck, seq, 10 + seq))
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,1,'accept',100,'{}')", (live,))
    s.db.commit()
    ran = []
    e = Engine(s, {"accept": lambda en, w, st: ran.append(w["sc_id"]), "prov_note": lambda en, w, st: ran.append("note")}, clock=lambda: 200, per_tick=3)
    assert [r["wo_id"] for r in e.due(200)] == [live]
    e.tick()
    assert ran == [2]


def test_a_step_keeps_one_user_across_calls_and_retries(tmp_path):
    s = setup(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) SELECT 9,conn_id,'sub2',password,can_do FROM users WHERE id=1")
    s.db.commit()
    rt = Runtime(s, {1: 1, 2: 2}, random.Random(5))
    wo = _wo(s, provider_id=2000078685)
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,0,'review',1,'{}')", (wo["id"],))
    st = s.db.execute("SELECT * FROM steps").fetchone()
    assert s.db.execute("SELECT count(*) FROM users WHERE can_do LIKE '%review%'").fetchone()[0] >= 2   # two candidates, so one pick proves the pin
    picks = {rt.user_for("HQ-NYC", "review", wo, st)[1][0] for _ in range(30)}
    assert len(picks) == 1


def test_rated_review_on_a_completed_wo_not_pending_confirmation_confirms_plainly_and_keeps_its_roll(tmp_path):
    _, _, seen = _review(tmp_path, {"star_rating": 100}, live={"Primary": "COMPLETED", "Extended": "PAID"})
    assert seen[-1][:2] == ("PUT", "/workorders/9/status") and not any(c[0] == "POST" for c in seen)
    _, _, seen = _review(tmp_path / "b", {"star_rating": 100}, live={"Primary": "COMPLETED", "Extended": "NO CHARGE"})
    assert not any(c[0] in ("POST", "PUT") for c in seen)


def test_rotate_user_hands_a_step_to_each_other_user_once_then_gives_up(tmp_path):
    s = setup(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) SELECT 9,conn_id,'sub2',password,can_do FROM users WHERE id=1")
    s.db.commit()
    rt = Runtime(s, {1: 1, 2: 2}, random.Random(5))
    wo = _wo(s, provider_id=2000078685)
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,0,'review',1,'{}')", (wo["id"],))
    st = s.db.execute("SELECT * FROM steps").fetchone()
    a = rt.user_for("HQ-NYC", "review", wo, st)[1][0]
    assert rt.rotate_user(wo, st)
    b = rt.user_for("HQ-NYC", "review", wo, st)[1][0]
    assert a != b and not rt.rotate_user(wo, st)   # both tried: the step fails for good
    log = s.db.execute("SELECT kind, username FROM refusal_log ORDER BY id").fetchall()   # B-134
    assert [r[0] for r in log] == ["review", "review"] and len({r[1] for r in log}) == 2


def test_a_user_a_step_kind_refused_is_tried_last_for_a_week(tmp_path):
    s = setup(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) SELECT 9,conn_id,'sub2',password,can_do FROM users WHERE id=1")
    s.db.commit()
    rt = Runtime(s, {1: 1, 2: 2}, random.Random(5))
    wo = _wo(s, provider_id=2000078685)
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,0,'review',1,'{}')", (wo["id"],))
    st = s.db.execute("SELECT * FROM steps").fetchone()
    a = rt.user_for("HQ-NYC", "review", wo, st)[1][0]
    rt.rotate_user(wo, st)
    for i in range(1, 15):   # fresh steps of the same kind never start with the refused user
        s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,?,'review',1,'{}')", (wo["id"], i))
        st2 = s.db.execute("SELECT * FROM steps WHERE seq=?", (i,)).fetchone()
        assert rt.user_for("HQ-NYC", "review", wo, st2)[1][0] != a
    s.put("refused", {k: 1.0 for k in s.get("refused")})   # a week later it is a normal candidate again
    assert rt.refused("review") == set()


def test_a_refused_user_is_still_used_when_nobody_else_can(tmp_path):
    s = setup(tmp_path)
    rt = Runtime(s, {1: 1, 2: 2}, random.Random(5))
    wo = _wo(s, provider_id=2000078685)
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,0,'review',1,'{}')", (wo["id"],))
    st = s.db.execute("SELECT * FROM steps").fetchone()
    a = rt.user_for("HQ-NYC", "review", wo, st)[1][0]
    assert not rt.rotate_user(wo, st)
    s.db.execute("INSERT INTO steps(wo_id,seq,kind,due_at,payload) VALUES(?,1,'review',1,'{}')", (wo["id"],))
    assert rt.user_for("HQ-NYC", "review", wo, s.db.execute("SELECT * FROM steps WHERE seq=1").fetchone())[1][0] == a


def test_check_in_attaches_a_seeded_asset_once_and_only_when_none_is_on_the_wo(tmp_path):
    s = setup(tmp_path)
    s.put("behavior", {"asset_on_site": 100})
    s.db.execute("INSERT INTO assets(id,location,tag,trade,type,created_at) VALUES(55,'HQ-NYC','T1','ELECTRICAL','Electrical Panel',0)")
    s.db.commit()
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    h = make_handlers(rt)["check_in"]
    wo = _wo(s, provider_id=2000078685, equipment="Electrical Panel")
    h(None, wo, step("check_in", visit=1))
    h(None, s.db.execute("SELECT * FROM work_orders").fetchone(), step("check_in", visit=2))
    assert [c for c in calls if c[3] == "/assets/workorders/9/attach"] == [("prov", "prov_user", "PUT", "/assets/workorders/9/attach")]
    assert json.loads(s.db.execute("SELECT ctx FROM work_orders").fetchone()[0])["asset_id"] == 55
    calls.clear()
    s.db.execute("UPDATE work_orders SET ctx=?", (json.dumps({**CTX, "provider_id": 2000078685, "asset_id": 7}),))
    s.db.commit()
    h(None, s.db.execute("SELECT * FROM work_orders").fetchone(), step("check_in", visit=1))
    assert not [c for c in calls if "attach" in c[3]]


def test_user_approved_invoice_skips_the_planned_resubmit(tmp_path):
    s = setup(tmp_path)
    calls = []
    sub, prov = FakeApp("sub", calls), FakeApp("prov", calls)
    sub.istatus = "APPROVED"
    rt = Runtime(s, {1: sub, 2: prov}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0, "invoice_approval": 0, "followup_found": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    assert prov.invoice_numbers == ["INV-5001-1"]   # no resubmit
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0


def test_resubmit_refused_with_1105_is_done_not_failed(tmp_path):
    from sc_activity_agent.client import ScError

    class Exists(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path == "/invoices" and self.invoice_numbers:
                raise ScError(400, '{"ErrorCode":1105,"ErrorMessage":"Invoice exists"}', path)
            return super().call(user, method, path, params, body, **kw)

    s = setup(tmp_path)
    rt = Runtime(s, {1: FakeApp("sub", []), 2: Exists("prov", [])}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0, "invoice_approval": 0, "followup_found": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0


def _plan_run(tmp_path, prov_cls, ctx=None):
    s = setup(tmp_path)
    calls = []
    sub, prov = FakeApp("sub", calls), prov_cls("prov", calls)
    rt = Runtime(s, {1: sub, 2: prov}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0, "invoice_approval": 0, "followup_found": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, ctx or CTX, NOW)
    e = Engine(s, make_handlers(rt), clock=after_plan(s), per_tick=50)
    for _ in range(len(plan) + 3):
        e.tick()
    return s, calls


def test_b106_a_person_created_the_invoice_first_so_decide_and_pay_have_nothing_to_act_on(tmp_path):
    from sc_activity_agent.client import ScError

    class Invoiced(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if path == "/invoices":
                raise ScError(400, '{"ErrorCode":1105,"ErrorMessage":"Invoice exists"}', path)
            return super().call(user, method, path, params, body, **kw)

    s, calls = _plan_run(tmp_path, Invoiced)
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0
    assert {r[0] for r in s.db.execute("SELECT state FROM steps WHERE kind IN ('invoice_decide','invoice_pay')")} == {"skipped"}
    assert not [c for c in calls if "/approve" in c[3] or "Payment" in c[3]]


def test_b106_a_person_closed_the_wo_as_no_charge_so_no_invoice_is_sent(tmp_path):
    class NoCharge(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                return {"Provider": {"Id": 2000078685}, "TradeId": 120881, "Status": {"Primary": "COMPLETED", "Extended": "NO CHARGE"}}
            return super().call(user, method, path, params, body, **kw)

    s, calls = _plan_run(tmp_path, NoCharge)
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0
    assert not [c for c in calls if c[3] == "/invoices"]


def test_b15_a_pm_wo_that_allows_no_invoice_ends_at_the_review(tmp_path):
    class NoInvoice(FakeApp):
        def call(self, user, method, path, params=None, body=None, **kw):
            if method == "GET" and path.startswith("/workorders/"):
                return {"Provider": {"Id": 2000078685}, "TradeId": 120881, "Status": {"Primary": "COMPLETED"}, "CanCreateInvoice": False}
            return super().call(user, method, path, params, body, **kw)

    s, calls = _plan_run(tmp_path, NoInvoice, ctx={**CTX, "pm": True})
    assert s.db.execute("SELECT COUNT(*) FROM steps WHERE state='failed'").fetchone()[0] == 0
    assert not [c for c in calls if c[3] == "/invoices"]
    assert {r[0] for r in s.db.execute("SELECT state FROM steps WHERE kind IN ('invoice_decide','invoice_pay')")} == {"skipped"}
    s2, calls2 = _plan_run(tmp_path / "b", NoInvoice)   # not PM: the flag is ignored and an invoice is sent as before
    assert [c for c in calls2 if c[3] == "/invoices"]


def test_b106_invoice_decide_and_pay_with_no_invoice_id_do_nothing(tmp_path):
    s = setup(tmp_path)
    calls = []
    rt = Runtime(s, {1: FakeApp("sub", calls), 2: FakeApp("prov", calls)}, random.Random(1))
    h = make_handlers(rt)
    wo = _wo(s, provider_id=2000078685)
    for kind, p in (("invoice_decide", {"approve": True}), ("invoice_pay", {})):
        n = len(calls)
        Engine(s, h, clock=lambda: NOW).handlers[kind](None, wo, {"kind": kind, "due_at": NOW, "seq": 1, "payload": json.dumps(p)})
        assert not [c for c in calls[n:] if c[2] != "GET"]


def test_b110_text_names_the_wo_so_two_wos_of_one_trade_differ():
    import random
    from sc_activity_agent import content
    a = dict(trade="HVAC", equipment="walk-in cooler", area="kitchen", location="Store 12", issue="not cooling", amount="$400", nte="$300")
    b = dict(a, equipment="rooftop unit", area="sales floor", location="Store 88")
    for role, sit in [("provider", "invoice"), ("provider", "proposal"), ("subscriber", "invoice_ok"), ("subscriber", "invoice_no_hours")]:
        out = {"a": set(), "b": set()}
        for seed in range(60):
            out["a"].add(content.note(role, sit, a, random.Random(seed)))
            out["b"].add(content.note(role, sit, b, random.Random(seed)))
        assert any("walk-in cooler" in t or "Store 12" in t for t in out["a"]), (role, sit)
        assert not any("rooftop unit" in t for t in out["a"])


@pytest.mark.parametrize("trade,pct,live,expected", [("HVAC", 100, {}, True), ("HVAC", 0, {}, False), ("PLUMBING", 100, {}, False),
                                                    ("HVAC", 100, {"AssetCount": 1}, False), ("REFRIGERATION", 100, {}, False)])
def test_final_check_out_adds_a_refrigerant_asset_to_an_rt_wo_without_one(tmp_path, trade, pct, live, expected):
    s = setup(tmp_path)
    s.put("behavior", {"rt_asset": pct})
    s.db.execute("UPDATE locations SET subscriber_id=5 WHERE store_id='HQ-NYC'")
    s.db.execute("INSERT INTO assets(id,location,tag,trade,type,created_at) VALUES(55,'HQ-NYC','R1','HVAC','RTU',0)")
    wo = _wo(s, provider_id=2000078685, techs={"1.0": 2})
    s.db.execute("UPDATE work_orders SET trade=? WHERE id=?", (trade, wo["id"]))
    s.db.commit()
    wo = s.db.execute("SELECT * FROM work_orders WHERE id=?", (wo["id"],)).fetchone()
    sent = []

    def prov(user, method, path, params=None, body=None, **kw):
        sent.append((path, body))
        return {"Status": {"Primary": "IN PROGRESS"}, "Provider": {"Id": 2000078685}, **live} if path == "/workorders/9" else {}
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    rt.apps[2].call = prov
    make_handlers(rt)["check_out"](None, wo, {"kind": "check_out", "due_at": NOW, "payload": json.dumps({"visit": 1, "final": True, "situation": "complete"})})
    paths = [p for p, _ in sent]
    assert [b for p, b in sent if p == "/assets/workorders/9/attach"] == ([{"AssetId": 55}] if expected else [])
    if expected:
        assert paths.index("/assets/workorders/9/attach") < paths.index("/workorders/9/universalCheckOut")


def test_a_late_submission_moves_the_decision_so_the_review_time_counts_from_it(tmp_path):
    s = setup(tmp_path)
    rt = Runtime(s, {1: FakeApp("sub", []), 2: FakeApp("prov", [])}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    q = "SELECT * FROM steps WHERE kind=? ORDER BY seq LIMIT 1"
    sub, dec, pay = (s.db.execute(q, (k,)).fetchone() for k in ("invoice_submit", "invoice_decide", "invoice_pay"))
    wo = s.db.execute("SELECT * FROM work_orders").fetchone()
    e = Engine(s, make_handlers(rt), clock=lambda: sub["due_at"])
    hold_decision(rt, wo, sub, "invoice_decide", e)   # on time: nothing moves
    assert s.db.execute(q, ("invoice_decide",)).fetchone()["due_at"] == dec["due_at"]
    late = sub["due_at"] + 10 * 86400
    e.clock = lambda: late
    hold_decision(rt, wo, sub, "invoice_decide", e)
    new, new_pay = s.db.execute(q, ("invoice_decide",)).fetchone(), s.db.execute(q, ("invoice_pay",)).fetchone()
    k = json.loads(new["payload"])["after_days"]
    day = lambda t: dt.datetime.fromtimestamp(t, e.zone("HQ-NYC")).date()
    assert day(new["due_at"]) == planner._biz_day(day(late), k, [0, 1, 2, 3, 4])
    assert new_pay["due_at"] > new["due_at"] and new_pay["due_at"] >= pay["due_at"]


def test_a_user_rejection_gives_the_revised_proposal_its_own_review_wait(tmp_path):
    s, _ = _proposal_plan(tmp_path, "Rejected", 100)
    rows = s.db.execute("SELECT kind, due_at, payload FROM steps WHERE kind LIKE 'proposal%' ORDER BY seq").fetchall()
    added = [(a, b) for a, b in zip(rows[2:], rows[3:]) if a["kind"] == "proposal_create" and b["kind"] == "proposal_decide"]
    assert added and all(json.loads(b["payload"])["after_days"] >= 1 and b["due_at"] > a["due_at"] for a, b in added)


def _held_run(tmp_path, kind, status):
    """One decide step against an item a person put On Hold: (store, calls, step rows of that kind after the run)."""
    s = setup(tmp_path)
    calls = []
    sub = FakeApp("sub", calls)
    sub.pstatus, sub.istatus = (status, "OPEN") if kind == "proposal_decide" else ("Pending", status)
    rt = Runtime(s, {1: sub, 2: FakeApp("prov", calls)}, random.Random(1))
    plan = planner.build_plan(random.Random(4), NOW, {"proposal_rate": 100 if kind == "proposal_decide" else 0})
    add_plan(s, "HQ-NYC", "HVAC", 5001, plan, CTX, NOW)
    s.db.execute("UPDATE work_orders SET ctx=json_set(ctx,'$.invoice_id',777,'$.proposal_id',888)")
    s.db.commit()
    return s, rt, calls


def test_a_proposal_or_invoice_a_person_put_on_hold_is_decided_later_not_now_and_never_twice(tmp_path):
    for kind, status, write in (("proposal_decide", "On Hold", "/proposals/"), ("invoice_decide", "ON HOLD", "/invoices/")):
        s, rt, calls = _held_run(tmp_path / kind, kind, status)
        wo = _row(s)
        before = s.db.execute("SELECT * FROM steps WHERE kind=? ORDER BY seq", (kind,)).fetchone()
        n = s.db.execute("SELECT COUNT(*) FROM steps WHERE wo_id=?", (wo["id"],)).fetchone()[0]
        h = make_handlers(rt)[kind]
        h(None, wo, before)
        assert not any(c[2] == "PUT" and write in c[3] for c in calls)   # no approve or reject while it is on hold
        rows = s.db.execute("SELECT * FROM steps WHERE wo_id=? AND kind=? ORDER BY seq", (wo["id"], kind)).fetchall()
        later = [r for r in rows if json.loads(r["payload"]).get("held")]
        assert len(later) == 1 and later[0]["due_at"] > before["due_at"] and s.db.execute("SELECT COUNT(*) FROM steps WHERE wo_id=?", (wo["id"],)).fetchone()[0] == n + 1
        h(None, wo, later[0])   # still on hold the second time: it decides anyway, it does not defer again
        assert any(c[2] == "PUT" and write in c[3] for c in calls)
        assert s.db.execute("SELECT COUNT(*) FROM steps WHERE wo_id=? AND kind=?", (wo["id"], kind)).fetchone()[0] == len(rows)


def test_hold_sliders_put_the_item_on_hold_with_a_comment_then_decide_after_the_wait(tmp_path):
    for kind, key, hold_path, status, approve in (("proposal_decide", "proposal_hold", "/proposals/888/onhold", "Pending", True),
                                                  ("invoice_decide", "invoice_hold", "/invoices/777/onhold", "OPEN", True),
                                                  ("invoice_decide", "invoice_hold", "/invoices/777/onhold", "OPEN", False)):
        s, rt, calls = _held_run(tmp_path / f"{kind}{approve}", kind, status)
        s.put("behavior", {key: 100})
        wo = _row(s)
        st = s.db.execute("SELECT * FROM steps WHERE kind=? ORDER BY seq", (kind,)).fetchone()
        s.db.execute("UPDATE steps SET payload=? WHERE id=?", (json.dumps({"approve": approve}), st["id"]))
        st = s.db.execute("SELECT * FROM steps WHERE id=?", (st["id"],)).fetchone()
        h = make_handlers(rt)[kind]
        h(None, wo, st)
        held = [c for c in calls if c[2] == "PUT" and c[3] == hold_path]
        decided = lambda: [c for c in calls if c[2] == "PUT" and c[3].rsplit("/", 1)[-1] in ("approve", "reject")]
        assert len(held) == 1 and not decided()
        later = [r for r in s.db.execute("SELECT * FROM steps WHERE wo_id=? AND kind=?", (wo["id"], kind)) if json.loads(r["payload"]).get("held")]
        assert len(later) == 1 and later[0]["due_at"] > st["due_at"]
        h(None, wo, later[0])
        assert len([c for c in calls if c[2] == "PUT" and c[3] == hold_path]) == 1 and decided()   # held once, then decided
