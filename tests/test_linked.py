"""B-27 linked work orders: planner steps, generator rows, the incident parent roll and the found/followup/incident handlers."""
import json
import random

from sc_activity_agent import generator, planner
from sc_activity_agent.client import ScError
from sc_activity_agent.creator import Creator
from sc_activity_agent.engine import add_plan
from sc_activity_agent.handlers import Runtime, linked
from sc_activity_agent.store import Store

NOW = 1_761_566_400  # Mon 2025-10-27 12:00 UTC (08:00 New York)


def prob(name, trade):
    return {"Name": name, "Trade": trade, "TradeId": 1, "Priority": "NORMAL", "Category": {"Default": "REPAIR"}, "CategoryId": 9, "Nte": "500"}


IL = {"ProblemTypes": [
    {"Name": "Doors", "Items": [{"Name": "Exterior Door ", "Problems": [prob("Door and frame replacement", "DOORS")]},
                                {"Name": "Automatic Door", "Problems": [prob("Noisy", "DOORS")]}]},
    {"Name": "Elec", "Items": [{"Name": "Panel", "Problems": [prob("Breaker tripping", "ELECTRICAL"), prob("Panel upgrade Bid", "ELECTRICAL")]},
                               {"Name": "Lighting", "Problems": [prob("All lights out", "ELECTRICAL")]}]},
    {"Name": "General Repairs", "Items": [{"Name": "General Repairs", "Problems": [
        prob("Disaster Recovery", "GENERAL MAINTENANCE"), prob("Water damage restoration", "GENERAL MAINTENANCE")]}]},
    {"Name": "Windows", "Items": [{"Name": "Windows/Glass Repairs", "Problems": [prob("Board-up needed", "GENERAL MAINTENANCE")]}]}]}
OURS = ["DOORS", "ELECTRICAL", "GENERAL MAINTENANCE"]


class FakeApp:
    def __init__(self):
        self.calls, self.next_id, self.refuse = [], 9001, False

    def call(self, user, method, path, params=None, body=None, **kw):
        self.calls.append((method, path, body))
        if path == "/users/current/profile":
            return {"UserProfile": {"DefaultScUserSetupId": 3151, "Dashboards": [{"SetupId": 3151, "Name": "Asset Dashboard"}]}}
        if path.endswith("/headers"):
            return {"Headers": [{"Id": 110058, "DashboardId": 3151}]}
        if path.endswith("/issuelist"):
            return IL
        if path.startswith("/GetPrimaryRankedProviderTrades"):
            return [{"Trade": t, "TradeId": n} for n, t in enumerate(OURS)]
        if path.startswith("/GetPrimaryRankedProviderLocations"):
            return [10]
        if (method, path) == ("POST", "/workorders"):
            if self.refuse:
                raise ScError(400, "refused", path)
            self.next_id += 1
            return {"id": self.next_id}
        return {}

    def creates(self):
        return [b for m, p, b in self.calls if (m, p) == ("POST", "/workorders")]


def setup(tmp_path, behavior=None):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(1,'subscriber','S','c','x',NULL)")
    s.db.execute("INSERT INTO connections VALUES(2,'provider','P','c','x',77)")
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(1,1,'sub',?,'[\"create_wo\"]')", (s.enc("pw"),))
    s.db.execute("INSERT INTO locations(store_id,db_id,subscriber_id,name,lat,lon,tz) VALUES('HQ',10,5,'HQ',1,2,'America/New_York')")
    s.db.commit()
    s.put("behavior", {"photo_before": 0, "asset_on_create": 0, **(behavior or {})})
    app = FakeApp()
    rt = Runtime(s, {1: app}, random.Random(1))
    return s, app, rt, Creator(s, rt, random.Random(2), clock=lambda: NOW + 9 * 3600)


def kinds(plan):
    return [p["kind"] for p in plan]


def test_plan_adds_found_and_followup_only_to_an_ordinary_wo_when_rolled():
    on = {**planner.DEFAULTS, "followup_found": 100}
    k = kinds(planner.build_plan(random.Random(4), NOW, on))
    assert "found" in k and "followup" in k and k.index("found") < k.index("followup")
    assert "found" not in kinds(planner.build_plan(random.Random(4), NOW, on, role="child"))
    assert "found" not in kinds(planner.build_plan(random.Random(4), NOW, {**planner.DEFAULTS, "followup_found": 0}))


def test_incident_plan_assesses_then_creates_the_children():
    plan = planner.build_plan(random.Random(4), NOW, {**planner.DEFAULTS, "followup_found": 100}, role="incident")
    k = kinds(plan)
    assert "found" not in k and k.index("incident") > max(i for i, s in enumerate(plan) if s["kind"] == "check_out")
    assert any(s["kind"] == "prov_note" and s["payload"].get("situation") == "assess" for s in plan)


def test_incident_only_rows_are_never_picked_for_an_ordinary_wo():
    pool = generator.eligible(generator.issues(IL), set(OURS))
    assert not any(i["problem"] in ("Door and frame replacement", "Water damage restoration") for i in pool)
    assert generator.find(generator.issues(IL), "exterior door", " DOOR AND FRAME REPLACEMENT")["trade"] == "DOORS"
    assert generator.find(generator.issues(IL), "Exterior Door", "Nothing") is None


def test_every_incident_template_row_names_a_row_of_the_shipped_issue_list():
    from test_issue_list import issue_rows   # tests is not a package; pytest puts this folder on sys.path
    rows = {(r.get("B", "").strip().lower(), r.get("C", "").strip().lower()) for r in issue_rows()}
    for key, t in generator.INCIDENTS.items():
        for _, item, problem in t["rows"]:
            assert (item.lower(), problem.lower()) in rows, (key, item, problem)
    assert tuple(x.lower() for x in generator.INCIDENT_PARENT) in rows


def test_incident_roll_creates_a_disaster_recovery_parent_and_only_one_open_per_location(tmp_path):
    s, app, rt, c = setup(tmp_path, {"followup_incident": 100})
    loc = rt.location("HQ")
    c.create(loc)
    body = app.creates()[0]
    assert body["ProblemCode"] == "Disaster Recovery" and body["Description"].startswith("Incident: ") and "FollowupWorkOrder" not in body
    ctx = json.loads(s.db.execute("SELECT ctx FROM work_orders").fetchone()[0])
    assert ctx["incident"] in generator.INCIDENTS and ctx["damage"]
    steps = [r[0] for r in s.db.execute("SELECT kind FROM steps")]
    assert "incident" in steps and "proposal_create" not in steps
    c.create(loc)   # an incident is still open here, so this one is ordinary
    assert app.creates()[1]["ProblemCode"] != "Disaster Recovery"


def wo_row(s, ctx, trade="DOORS", sc_id=5000):
    add_plan(s, "HQ", trade, sc_id, [], {"trade": trade, "location": "HQ", "issue": "Noisy", "equipment": "Automatic Door", **ctx}, NOW)
    return s.db.execute("SELECT * FROM work_orders WHERE sc_id=?", (sc_id,)).fetchone()


def handlers(s, rt):
    notes = []

    def call(wo, step, method, path, **kw):
        notes.append((step["kind"], kw["body"]["Note"]))

    h = linked.build(rt, call, lambda wo: json.loads(wo["ctx"]))
    fresh = lambda wo: s.db.execute("SELECT * FROM work_orders WHERE id=?", (wo["id"],)).fetchone()
    return h, notes, fresh


def test_found_then_followup_creates_one_linked_child_with_the_parent_asset(tmp_path):
    s, app, rt, c = setup(tmp_path)
    h, notes, fresh = handlers(s, rt)
    wo = wo_row(s, {"asset_id": 42})
    h["found"](None, fresh(wo), {"kind": "found"})
    f = json.loads(fresh(wo)["ctx"])["found"]
    assert f["pick"]["trade"] in ("GENERAL MAINTENANCE", "ELECTRICAL") and "bid" not in f["pick"]["problem"].lower() and f["pick"]["problem"] != "Disaster Recovery"
    h["followup"](None, fresh(wo), {"kind": "followup"})
    h["followup"](None, fresh(wo), {"kind": "followup"})   # a retried step does not create it again
    assert len(app.creates()) == 1
    body = app.creates()[0]
    assert body["FollowupWorkOrder"] == 5000 and body["Description"].startswith("Found on WO 5000: ")
    assert any(p == "/assets/workorders/9002/attach" for m, p, b in app.calls)
    child = s.db.execute("SELECT ctx FROM work_orders WHERE sc_id=9002").fetchone()
    assert json.loads(child[0])["parent"] == 5000
    assert [k for k, _ in notes] == ["found", "followup", "followup"]


def test_incident_creates_each_child_once_and_lists_them(tmp_path):
    s, app, rt, c = setup(tmp_path)
    h, notes, fresh = handlers(s, rt)
    wo = wo_row(s, {"incident": "storefront", "damage": "a car hit it"}, trade="GENERAL MAINTENANCE")
    h["incident"](None, fresh(wo), {"kind": "incident"})
    bodies = app.creates()
    assert [b["ProblemCode"] for b in bodies] == ["Board-up needed", "Door and frame replacement", "All lights out"]   # rows not in the list are skipped
    assert all(b["FollowupWorkOrder"] == 5000 for b in bodies) and bodies[0]["Description"].startswith("Part 1 of 3 of the incident on WO 5000: a car hit it.")
    h["incident"](None, fresh(wo), {"kind": "incident"})
    assert len(app.creates()) == 3 and "WO 9002" in notes[0][1]


def test_a_refused_child_is_logged_not_retried(tmp_path):
    s, app, rt, c = setup(tmp_path)
    h, notes, fresh = handlers(s, rt)
    app.refuse = True
    wo = wo_row(s, {"incident": "storefront", "damage": "a car hit it"}, trade="GENERAL MAINTENANCE")
    h["incident"](None, fresh(wo), {"kind": "incident"})
    h["incident"](None, fresh(wo), {"kind": "incident"})
    assert len(app.creates()) == 3 and len(s.get("create_errors")) == 3 and not notes


def prior_wo(s, days, sc_id=5000, **ctx):
    """B-13/B-28: a finished WO of ours (done check_out) created `days` ago, for the Automatic Door issue."""
    add_plan(s, "HQ", "DOORS", sc_id, [{"kind": "check_out", "due_at": NOW, "payload": {}}], {"trade": "DOORS", "location": "HQ", "issue": "Noisy", "equipment": "Automatic Door", **ctx}, NOW + 9 * 3600 - days * 86400)
    s.db.execute("UPDATE steps SET state='done'")
    s.db.commit()


def test_repeat_issue_reuses_issue_and_asset_of_a_finished_wo_without_a_recall_link(tmp_path):
    s, app, rt, c = setup(tmp_path, {"repeat_issue": 100, "recall": 0, "followup_incident": 0})
    prior_wo(s, 45, asset_id=777)
    c.create(rt.location("HQ"))
    body = app.creates()[0]
    assert body["ProblemCode"] == "Noisy" and "RecallWorkOrder" not in body
    assert ("PUT", "/assets/workorders/9002/attach", {"AssetId": 777}) in app.calls
    ctx = json.loads(s.db.execute("SELECT ctx FROM work_orders WHERE sc_id=9002").fetchone()[0])
    assert ctx["repeat_of"] == 5000 and ctx["asset_id"] == 777


def test_recall_links_a_wo_30_days_old_or_less_and_a_repeat_is_not_picked_inside_that_window(tmp_path):
    s, app, rt, c = setup(tmp_path, {"repeat_issue": 0, "recall": 100, "followup_incident": 0})
    prior_wo(s, 10)
    c.create(rt.location("HQ"))
    assert app.creates()[0]["RecallWorkOrder"] == 5000
    assert json.loads(s.db.execute("SELECT ctx FROM work_orders WHERE sc_id=9002").fetchone()[0])["recall_of"] == 5000
    s.put("behavior", {"repeat_issue": 100, "recall": 0, "followup_incident": 0, "photo_before": 0, "asset_on_create": 0})
    c.create(rt.location("HQ"))   # the only finished WO is 10 days old: too young for a repeat, so this one is ordinary
    assert "RecallWorkOrder" not in app.creates()[1]
    assert json.loads(s.db.execute("SELECT ctx FROM work_orders WHERE sc_id=9003").fetchone()[0]).get("repeat_of") is None


def test_an_issue_repeats_at_most_three_times(tmp_path):
    s, app, rt, c = setup(tmp_path, {"repeat_issue": 100, "recall": 0, "followup_incident": 0})
    prior_wo(s, 45)
    for _ in range(4):
        c.create(rt.location("HQ"))
    assert [json.loads(r[0]).get("repeat_of") for r in s.db.execute("SELECT ctx FROM work_orders WHERE sc_id>9000 ORDER BY sc_id")][:4].count(5000) == 3
