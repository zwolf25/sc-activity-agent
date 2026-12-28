import random
import threading

from sc_activity_agent import assets, creator
from sc_activity_agent.client import ScError
from sc_activity_agent.creator import Creator
from sc_activity_agent.store import Store

NOW = 1_761_566_400  # Mon 2025-10-27 12:00 UTC (08:00 New York)
IL = {"ProblemTypes": [{"Name": "Doors", "Items": [{"Name": "Automatic Door", "Problems": [
    {"Name": "Noisy", "Trade": "DOORS", "TradeId": 1, "Priority": "NORMAL", "Category": {"Default": "REPAIR"}, "CategoryId": 9, "Nte": "500"}]}]},
    {"Name": "Elec", "Items": [{"Name": "Panel", "Problems": [
        {"Name": "Breaker", "Trade": "ELECTRICAL", "TradeId": 2, "Priority": "NORMAL", "Category": {"Default": "REPAIR"}, "CategoryId": 9, "Nte": "100"}]}]}]}


class FakeApp:
    def __init__(self):
        self.calls = []
        self.users = []
        self.dups = []

    def call(self, user, method, path, params=None, body=None, **kw):
        self.calls.append((method, path, body))
        self.users.append(user[0])
        if path == "/users/current/profile":
            return {"UserProfile": {"DefaultScUserSetupId": 3151, "Dashboards": [{"SetupId": 3151, "Name": "Asset Dashboard"}]}}
        if path.endswith("/headers"):
            return {"Headers": [{"Id": 110058, "DashboardId": 3151}]}
        if path.endswith("/issuelist"):
            return IL
        if path == "/issuelist/issuechoice":
            if params["equipmentType"] == "Panel":
                raise ScError(400, "Cannot find issue choice", path)
            return {}
        if path.startswith("/GetPrimaryRankedProviderTrades"):
            return [{"Trade": "DOORS", "TradeId": 1}]
        if path.startswith("/GetPrimaryRankedProviderLocations"):
            return [10]
        if path.endswith("/duplicates/open"):
            return self.dups
        if path == "/workorders/solvedissue":
            return None
        if method == "POST":
            return {"id": 9001}


def setup(tmp_path, per_month=2000):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(1,'subscriber','S','c','x',NULL)")
    s.db.execute("INSERT INTO connections VALUES(2,'provider','P','c','x',77)")
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(1,1,'sub',?,'[\"create_wo\"]')", (s.enc("pw"),))
    s.db.execute("INSERT INTO locations(store_id,db_id,subscriber_id,name,lat,lon,tz) VALUES('HQ',10,5,'HQ',1,2,'America/New_York')")
    s.db.commit()
    s.put("behavior", {"wo_per_month": per_month})
    app = FakeApp()
    from sc_activity_agent.handlers import Runtime
    return s, app, Creator(s, Runtime(s, {1: app}, random.Random(1)), random.Random(2), clock=lambda: NOW + 9 * 3600)


def test_creates_only_rank_one_trade_and_persists_plan(tmp_path):
    s, app, c = setup(tmp_path)
    out = c.tick()
    assert out == [("HQ", 9001)]
    post = next(b for m, p, b in app.calls if m == "POST" and p == "/workorders")
    assert post["ContractInfo"]["TradeName"] == "DOORS" and post["IssueListHeaderId"] == 110058 and "Status" not in post
    assert s.db.execute("SELECT COUNT(*) FROM steps").fetchone()[0] > 5


def test_wo_routed_to_a_provider_we_do_not_hold_is_cancelled_and_the_trade_skipped(tmp_path):
    s, app, c = setup(tmp_path)
    real = app.call
    app.call = lambda user, method, path, *a, **kw: {"Provider": {"Id": 999}} if (method, path) == ("GET", "/workorders/9001") else real(user, method, path, *a, **kw)
    out = c.tick()
    assert len(out) == 1 and "provider 999" in out[0][1] and s.db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == 0
    assert any(m == "PUT" and p == "/workorders/9001/status" for m, p, b in app.calls)
    assert s.get("rank1_foreign") == {"HQ": ["DOORS"]} and c.our_trades({"store_id": "HQ", "subscriber_id": 5, "db_id": 10}) == set()


def test_wo_routed_to_another_of_our_providers_uses_that_provider(tmp_path):
    s, app, c = setup(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(3,'provider','P2','c','x',88)")
    s.db.commit()
    real = app.call
    app.call = lambda user, method, path, *a, **kw: {"Provider": {"Id": 88}} if (method, path) == ("GET", "/workorders/9001") else real(user, method, path, *a, **kw)
    assert c.tick() == [("HQ", 9001)]
    assert '"provider_id": 88' in s.db.execute("SELECT ctx FROM work_orders").fetchone()[0]


def test_failed_create_is_not_retried_and_is_logged(tmp_path):
    s, app, c = setup(tmp_path)
    s.db.execute("DELETE FROM connections WHERE side='provider'")
    s.db.commit()
    first = c.tick()
    assert "no eligible trade" in first[0][1]
    assert s.get("create_errors")
    assert not [1 for m, p, b in app.calls if m == "POST" and p == "/workorders"]


def test_paused_and_weekend_create_nothing(tmp_path):
    s, app, c = setup(tmp_path)
    s.put("paused_at", NOW)
    assert c.tick() == []
    s.put("paused_at", None)
    c.clock = lambda: NOW + 5 * 86400 + 9 * 3600  # Saturday
    assert c.tick() == []


def test_unresolvable_issue_is_redrawn_not_posted(tmp_path):
    s, app, c = setup(tmp_path)
    orig = app.call

    def both_trades(user, method, path, params=None, body=None, **kw):
        if path.startswith("/GetPrimaryRankedProviderTrades"):
            return [{"Trade": "DOORS", "TradeId": 1}, {"Trade": "ELECTRICAL", "TradeId": 2}]
        return orig(user, method, path, params, body, **kw)
    app.call = both_trades
    s.put("trade_mix", {"ELECTRICAL": 1000, "DOORS": 1})   # Panel is drawn first almost always, and it does not resolve
    assert c.tick() == [("HQ", 9001)]
    posts = [b for m, p, b in app.calls if m == "POST" and p == "/workorders"]
    assert len(posts) == 1 and posts[0]["IssueRequestInfo"]["AssetType"] == "Automatic Door"


def test_resync_rereads_rank_one_and_records_skipped_trades(tmp_path):
    s, app, c = setup(tmp_path)
    loc = s.db.execute("SELECT * FROM locations").fetchone()
    s.put("rank1", {"HQ": {"at": NOW + 9 * 3600, "trades": ["STALE"], "owners": {"STALE": 1}}})   # fresh cache: normal reads would trust it
    assert c.our_trades(loc) == {"STALE"}
    s.put("rank1", {"HQ": {"at": NOW + 9 * 3600, "trades": ["STALE"]}})   # an older entry without owners is re-read, so WOs get a provider
    assert c.our_trades(loc) == {"DOORS"} and "owners" in s.get("rank1")["HQ"]
    s.put("rank1", {"HQ": {"at": NOW + 9 * 3600, "trades": ["STALE"], "owners": {"STALE": 1}}})
    assert c.resync(loc) == {"DOORS"}
    hit = s.get("rank1")["HQ"]
    assert hit["trades"] == ["DOORS"] and hit["skipped"] == ["ELECTRICAL"]


def test_before_photo_is_attached_to_the_new_wo_only_when_on(tmp_path):
    import json
    s, app, c = setup(tmp_path / "off")
    c.tick()
    assert not [1 for m, p, b in app.calls if p.endswith("/attachments")]
    s, app, c = setup(tmp_path / "on")
    s.put("behavior", {"wo_per_month": 2000, "photo_before": 100})
    c.tick()
    assert [p for m, p, b in app.calls if p.endswith("/attachments")] == ["/workorders/9001/attachments"]
    assert json.loads(s.db.execute("SELECT ctx FROM work_orders").fetchone()[0])["photo_set"]


def test_a_refused_before_photo_does_not_lose_the_wo_plan(tmp_path):
    s, app, c = setup(tmp_path)
    s.put("behavior", {"wo_per_month": 2000, "photo_before": 100})
    orig = app.call

    def call(user, method, path, *a, **kw):
        if path.endswith("/attachments"):
            raise ScError(0, "paused", path)
        return orig(user, method, path, *a, **kw)
    app.call = call
    assert c.tick() == [("HQ", 9001)]
    assert s.db.execute("SELECT COUNT(*) FROM steps").fetchone()[0] > 5


def test_asset_id_is_sent_only_when_the_slider_is_on_and_the_location_has_a_match(tmp_path, monkeypatch):
    for pct, want in ((0, None), (100, 4242)):
        s, app, c = setup(tmp_path / str(pct))
        s.put("behavior", {"wo_per_month": 2000, "asset_on_create": pct})
        s.db.execute("INSERT INTO assets(id,location,tag,trade,type,created_at) VALUES(4242,'HQ','T1','DOORS','Automatic Door',0)")
        s.db.commit()
        monkeypatch.setitem(assets.ISSUE_ASSET, "Automatic Door", "Automatic Door")
        c.tick()
        post = next(b for m, p, b in app.calls if m == "POST" and p == "/workorders")
        assert post.get("AssetId") == want


def test_creates_from_the_user_dashboard_and_reads_it_once_an_hour(tmp_path):
    s, app, c = setup(tmp_path)
    assert c.dashboard(c.store.db.execute("SELECT * FROM locations").fetchone()) == 3151
    c.tick()
    c.dashboard(c.store.db.execute("SELECT * FROM locations").fetchone())
    assert sum(p == "/users/current/profile" for m, p, b in app.calls) == 1
    assert s.get("user_dashboard")["sub"]["id"] == 3151


def test_one_user_serves_a_whole_create(tmp_path):
    s, app, c = setup(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(3,1,'sub2',?,'[\"create_wo\"]')", (s.enc("pw"),))
    s.db.commit()
    for i in range(6):
        app.users.clear()
        s.db.execute("DELETE FROM work_orders")
        s.put("user_dashboard", {})
        loc = s.db.execute("SELECT * FROM locations").fetchone()
        c.create(loc)
        assert len(set(app.users)) == 1, app.users


def test_dashboard_falls_back_to_last_known_when_profile_fails(tmp_path):
    s, app, c = setup(tmp_path)
    loc = s.db.execute("SELECT * FROM locations").fetchone()
    c.dashboard(loc)
    s.put("user_dashboard", {"sub": {**s.get("user_dashboard")["sub"], "at": 0}})   # expired
    orig = app.call
    app.call = lambda user, method, path, *a, **kw: (_ for _ in ()).throw(ScError(500, "down", path)) if path.endswith("/profile") else orig(user, method, path, *a, **kw)
    assert c.dashboard(loc) == 3151


def test_alert_after_three_failed_creates_in_a_row(tmp_path, monkeypatch):
    from sc_activity_agent import alerts
    sent = []
    monkeypatch.setattr(alerts.Alerts, "create_failed", lambda self, n, loc, err: sent.append(n))
    s, app, c = setup(tmp_path)
    s.db.execute("DELETE FROM connections WHERE side='provider'")
    s.db.commit()
    for _ in range(3):
        s.put("create_slots", {"day": {"HQ": "2025-10-27"}, "due": [{"loc": "HQ", "at": c.clock() - 60}]})
        c.tick()
    assert sent == [3] and s.get("create_streak") == 3


def test_api_loops_survive_another_connection_writing(tmp_path):
    # a query left open across API calls pins an old snapshot: the next write fails at once with "database is locked"
    s, app, c = setup(tmp_path)
    s.db.execute("INSERT INTO connections VALUES(3,'provider','P2','c','x',88)")   # two rows, so each loop still has one unread
    s.db.execute("INSERT INTO locations(store_id,db_id,subscriber_id,name,lat,lon,tz) VALUES('HQ2',10,5,'HQ2',1,2,'America/New_York')")
    s.db.commit()
    other, real = Store(tmp_path), app.call

    def busy(*a, **kw):
        t = threading.Thread(target=lambda: other.log(action="other"))   # its own connection, like the engine thread
        t.start()
        t.join()
        r = real(*a, **kw)
        s.log(action="create_lookup")
        return r
    app.call = busy
    assert c.resync(s.db.execute("SELECT * FROM locations").fetchall()[0]) == {"DOORS"}
    s.drop("rank1")
    assert c.tick() == [("HQ", 9001)]


def test_check_users_survives_another_connection_writing(tmp_path, monkeypatch):
    s, *_ = setup(tmp_path)
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(2,1,'sub2',?,'[]')", (s.enc("pw"),))
    s.db.execute("UPDATE connections SET client_secret=?", (s.enc("x"),))
    s.db.commit()
    s.put("env", "sb2")
    other = Store(tmp_path)

    def check(store, *a):
        t = threading.Thread(target=lambda: other.log(action="other"))
        t.start()
        t.join()
        store.log(action="dashboard")
    monkeypatch.setattr(creator, "check_user", check)
    assert len(creator.check_users(s, 5, NOW)) == 2


def test_duplicate_check_skips_an_ordinary_create_when_the_issue_is_open(tmp_path):
    s, app, c = setup(tmp_path)
    app.dups = [{"TrackingNumber": 555}]
    assert c.tick() == [("HQ", "avoided, see the audit log")]
    dup = next(b for m, p, b in app.calls if p.endswith("/duplicates/open"))
    assert dup["PageIndex"] == 1 and dup["TradeId"] == 1 and dup["SetupId"] == 3151 and dup["ProblemCode"] == "Noisy"
    assert not [1 for m, p, b in app.calls if p == "/workorders"]
    assert "WO 555" in s.get("changes")[-1]["what"]


def test_duplicate_check_off_or_failing_never_blocks_a_create(tmp_path):
    s, app, c = setup(tmp_path)
    app.dups = [{"TrackingNumber": 555}]
    s.put("dup_check", False)
    assert c.tick() == [("HQ", 9001)]
    (tmp_path / "b").mkdir()
    s2, app2, c2 = setup(tmp_path / "b")
    app2.dups = "boom"   # not a list: treated as no duplicate
    assert c2.tick() == [("HQ", 9001)]


def test_solved_issue_replaces_the_create_and_falls_back_without_a_category_id(tmp_path):
    s, app, c = setup(tmp_path)
    s.put("behavior", {"wo_per_month": 2000, "solved_issue": 100})
    assert c.tick() == [("HQ", "avoided, see the audit log")]
    body = next(b for m, p, b in app.calls if p == "/workorders/solvedissue")
    assert body["Type"] == "DecisionTree" and body["CategoryId"] == 9 and body["LocationId"] == 10 and body["Source"] == "Web"
    assert not [1 for m, p, b in app.calls if p == "/workorders"]
    (tmp_path / "b").mkdir()
    s2, app2, c2 = setup(tmp_path / "b")
    s2.put("behavior", {"wo_per_month": 2000, "solved_issue": 100})
    prob = IL["ProblemTypes"][0]["Items"][0]["Problems"][0]
    prob["CategoryId"] = None
    try:
        assert c2.tick() == [("HQ", 9001)]   # no CategoryId: the call would be a 400, so the WO is created
    finally:
        prob["CategoryId"] = 9


def test_create_with_avoid_off_always_creates(tmp_path):
    s, app, c = setup(tmp_path)
    app.dups = [{"TrackingNumber": 555}]
    assert c.create(s.db.execute("SELECT * FROM locations").fetchone(), avoid=False) == 9001


def test_creation_times_roll_through_next_sunday_and_an_old_saved_day_still_reads(tmp_path):
    import datetime as dt
    from zoneinfo import ZoneInfo
    s, app, c = setup(tmp_path)   # NOW + 9 h is Monday 2025-10-27, 17:00 in New York
    ny = ZoneInfo("America/New_York")
    day = lambda x: dt.datetime.fromtimestamp(x, ny).date().isoformat()
    s.put("create_slots", {"day": {"HQ": "2025-10-27"}, "due": []})   # saved by 0.33: rolled through today
    c._roll_day(s.db.execute("SELECT * FROM locations").fetchone())
    got = s.get("create_slots")
    assert got["day"]["HQ"] == "2025-11-09"
    days = {day(x["at"]) for x in got["due"]}
    assert days and min(days) == "2025-10-28" and max(days) <= "2025-11-09" and "2025-11-03" in days   # nothing re-rolled for today, next week covered
    before = len(got["due"])
    c._roll_day(s.db.execute("SELECT * FROM locations").fetchone())
    assert len(s.get("create_slots")["due"]) == before   # rolled once


def test_a_slot_over_a_day_old_is_dropped_and_reroll_future_keeps_today(tmp_path):
    s, app, c = setup(tmp_path)
    n = c.clock()
    s.put("create_slots", {"day": {"HQ": "2025-11-09"}, "due": [{"loc": "HQ", "at": n - 2 * 86400}, {"loc": "HQ", "at": n + 60}, {"loc": "HQ", "at": n + 3 * 86400}]})
    c.tick()
    assert [x["at"] for x in s.get("create_slots")["due"]] == [n + 60, n + 3 * 86400]   # the 2-day-old slot is gone, later ones stay
    from sc_activity_agent import creator
    creator.reroll_future(s, n)
    got = s.get("create_slots")
    assert [x["at"] for x in got["due"]] == [n + 60] and got["day"]["HQ"] == "2025-10-27"   # today stays, the week is rolled again on the next tick


def test_a_due_slot_outside_the_activity_window_is_dropped_not_created(tmp_path):
    s, app, c = setup(tmp_path)   # clock: Monday 2025-10-27, 17:00 in New York
    creates = lambda: [b for m, p, b in app.calls if (m, p) == ("POST", "/workorders")]
    slot = lambda: s.put("create_slots", {"day": {"HQ": "2025-11-09"}, "due": [{"loc": "HQ", "at": c.clock() - 60}]})
    for window in ({"hours_start": 9, "hours_end": 12, "days": [0, 1, 2, 3, 4]}, {"hours_start": 9, "hours_end": 18, "days": [5, 6]}):   # hours moved earlier; Monday no longer an activity day
        s.put("behavior", {"wo_per_month": 2000, **window})
        slot()
        assert c.tick() == [] and not creates()
        assert s.get("create_slots")["due"] == [] and "outside the activity days and hours" in s.get("changes")[-1]["what"]
    s.put("behavior", {"wo_per_month": 2000, "hours_start": 9, "hours_end": 18, "days": [0, 1, 2, 3, 4]})
    slot()
    assert len(c.tick()) == 1 and len(creates()) == 1   # inside the window: created as before
