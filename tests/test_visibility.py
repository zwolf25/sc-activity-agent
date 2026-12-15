"""0.28.0: pause reason (B-122), permission view (B-128), reload issue list (B-123), WO links (B-125)."""
import json
import time

from fastapi.testclient import TestClient

from sc_activity_agent import update
from sc_activity_agent.engine import Engine
from sc_activity_agent.status import link_text
from sc_activity_agent.store import Store
from sc_activity_agent.web.app import create_app
from sc_activity_agent.web.routes_connections import permission_view


def test_pause_saves_who_and_resume_clears_it(tmp_path):
    s = Store(tmp_path)
    e = Engine(s, {})
    e.pause("console")
    assert s.get("pause_why")["by"] == "console"
    e.resume()
    assert s.get("pause_why") is None and s.get("paused_at") is None


def test_stale_update_pause_is_resumed_but_other_pauses_are_not(tmp_path):
    s = Store(tmp_path)
    e = Engine(s, {})
    e.pause("update")
    assert update.recover(s, e, clock=lambda: time.time() + 60) == []   # a young update pause may still be running
    assert update.recover(s, e, clock=lambda: time.time() + 1000)[0][0] == "resumed" and s.get("paused_at") is None
    e.pause("console")
    assert update.recover(s, e, clock=lambda: time.time() + 99999) == [] and s.get("paused_at") is not None


def test_banner_names_who_paused(tmp_path):
    s = Store(tmp_path)
    s.put("env", "sb2")
    c = TestClient(create_app(s))
    c.post("/pause")
    assert "Paused by console" in c.get("/dashboard").text


def test_reload_issue_list_deletes_the_cached_files(tmp_path):
    s = Store(tmp_path)
    s.put("env", "sb2")
    (tmp_path / "issuelist-7.json").write_text("{}")
    TestClient(create_app(s)).post("/issue-list/reload")
    assert not list(tmp_path.glob("issuelist-*.json"))


def test_permission_view_hides_a_refusal_once_the_roles_changed():
    zone = __import__("zoneinfo").ZoneInfo("UTC")
    now = time.time()
    snap = {"roles": ["a", "b"], "apm": True, "InvoiceLimit": 500.0, "at": now}
    same = {"1:invoice_decide": {"at": now, "perm": json.dumps([["a", "b"], True])}}
    changed = {"1:invoice_decide": {"at": now, "perm": json.dumps([["a"], True])}}
    v = permission_view(snap, same, 1, now, zone)
    assert v["roles"] == 2 and v["apm"] and v["limits"] == {"InvoiceLimit": 500.0} and v["refused"] == ["invoice_decide"]
    assert permission_view(snap, changed, 1, now, zone)["refused"] == []
    assert permission_view(None, {}, 1, now, zone) == {"read": None, "refused": []}


def test_link_text():
    assert link_text({}) == ""
    assert link_text({"parent": 9, "part": 2, "parts": 7}) == "part 2 of 7 of the incident on WO 9"
    assert link_text({"parent": 9}) == "follow-up to WO 9"
    assert "2 linked WOs: 5, 6" in link_text({"children": [{"wo": 5}, {"wo": 6}, {"wo": None}]})
    assert link_text({"found": {"child": 12}}) == "follow-up WO 12"
