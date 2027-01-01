import json
import random
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from sc_activity_agent import content, planner
from sc_activity_agent.client import RateLimiter, ScApp, ScError
from sc_activity_agent.store import Store

NOW = 1_761_220_800  # Thu 2025-10-23 08:00 America/New_York


def plans(n=400, **cfg):
    return [planner.build_plan(random.Random(i), NOW, cfg) for i in range(n)]


def test_plan_is_ordered_and_ends_in_approved_invoice():
    for p in plans(100):
        assert [s["due_at"] for s in p] == sorted(s["due_at"] for s in p)
        assert [s["kind"] for s in p[-2:]] == ["invoice_decide", "invoice_pay"] and p[-2]["payload"]["approve"] is True


def test_every_check_in_has_later_check_out_same_day_and_precedes_review():
    for p in plans(100):
        ins = [s for s in p if s["kind"] == "check_in"]
        outs = [s for s in p if s["kind"] == "check_out"]
        assert len(ins) == len(outs) >= 1
        for i, o in zip(ins, outs):
            assert o["due_at"] >= i["due_at"]
            assert o["due_at"] - i["due_at"] < 86400
        review = next(s for s in p if s["kind"] == "review")
        assert review["due_at"] > outs[-1]["due_at"]


def test_proposal_rate_and_check_in_after_proposal_approval():
    ps = plans(1000, proposal_rate=10)
    with_prop = [p for p in ps if any(s["kind"] == "proposal_create" for s in p)]
    assert 0.06 < len(with_prop) / 1000 < 0.14
    for p in with_prop:
        approved = [s for s in p if s["kind"] == "proposal_decide" and s["payload"]["approve"]][-1]
        first_in = next(s for s in p if s["kind"] == "check_in")
        assert first_in["due_at"] > approved["due_at"]


def test_review_decisions_average_the_set_activity_days_from_submission():
    tz = ZoneInfo("America/New_York")
    day = lambda t: datetime.fromtimestamp(t, tz).date()
    for kind, submit in (("proposal_decide", "proposal_create"), ("invoice_decide", "invoice_submit")):
        key = kind.split("_")[0] + "_review_days"
        for avg in (1, 3, 6):
            waits = []
            for p in plans(600, proposal_rate=100, proposal_approval=50, invoice_approval=50, **{key: avg}):
                last = None
                for s in p:
                    if s["kind"] == submit:
                        last = day(s["due_at"])
                    elif s["kind"] == kind:
                        n, d = 0, last
                        while d < day(s["due_at"]):
                            d += timedelta(days=1)
                            n += d.weekday() < 5
                        assert 1 <= n <= 2 * avg - 1
                        waits.append(n)
            assert abs(sum(waits) / len(waits) - avg) < 0.25
    assert planner.DEFAULTS["proposal_review_days"] == planner.DEFAULTS["invoice_review_days"] == 3


def test_first_time_fix_controls_visit_count():
    first = lambda p: [s for s in p if s["kind"] == "check_in" and not s["payload"].get("tech")]
    assert sum(len(first(p)) > 1 for p in plans(1000, first_time_fix=100)) == 0
    assert 400 < sum(len(first(p)) > 1 for p in plans(1000, first_time_fix=50)) < 600


def test_multi_tech_visits_pair_a_second_tech_inside_the_first():
    ps = plans(1000, multi_tech=100)
    assert sum(any(s["payload"].get("tech") for s in p) for p in ps) > 900
    assert not any(s["payload"].get("tech") for p in plans(300, multi_tech=0) for s in p)
    for p in ps:
        by = {}
        for s in p:
            if s["kind"] in ("check_in", "check_out"):
                by[(s["kind"], s["payload"]["visit"], s["payload"].get("tech", 0))] = s["due_at"]
        for (kind, v, t), at in by.items():
            if kind == "check_in" and t:
                assert by[("check_in", v, 0)] < at < by[("check_out", v, 0)] and at < by[("check_out", v, t)]


def test_rejected_invoice_is_resubmitted():
    for p in plans(300, invoice_approval=0):
        kinds = [(s["kind"], s["payload"].get("approve")) for s in p if s["kind"].startswith("invoice")]
        assert kinds == [("invoice_submit", None), ("invoice_decide", False), ("invoice_submit", None),
                         ("invoice_decide", True), ("invoice_pay", None)]


def test_notes_fill_every_slot_for_every_situation():
    ctx = dict(trade="HVAC", issue="Unit not cooling", location="HQ-NYC", sched_day="Monday", eta="9:00 AM",
               eta_end="11:00 AM", area="mechanical room", equipment="rooftop unit", amount="$450.00", nte="$300.00",
               # B-27 slots, always passed by the linked-WO handlers
               finding="a problem with the electrical panel (breaker issues)", child_trade="electrical", child=370000001,
               damage="a roof leak flooded the sales floor", trades_needed="electrical, janitorial", children="WO 370000002 (janitorial, make safe)")
    rng = random.Random(1)
    for (role, situation) in content.T:
        for _ in range(20):
            out = content.note(role, situation, ctx, rng)
            assert out and not re.search(r"[{}]", out)


def test_note_reports_missing_slot():
    with pytest.raises(ValueError):
        content.note("provider", "ack", {}, random.Random(1))


def test_rate_limiter_waits_when_window_full():
    t = [0.0]
    slept = []
    rl = RateLimiter(per_min=3, clock=lambda: t[0], sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    for _ in range(3):
        rl.wait()
    assert not slept
    rl.wait()
    assert slept and 59 < slept[0] < 61


def fake(responses):
    calls = []

    def transport(method, url, headers, data):
        calls.append((method, url, data))
        r = responses.pop(0) if responses else (200, "{}")
        return r
    return transport, calls


def test_auth_error_mapping_and_token_cache(tmp_path):
    tok = (200, json.dumps({"access_token": "T", "expires_in": 600}))
    tr, calls = fake([tok, (200, '{"a":1}'), (200, '{"a":2}')])
    app = ScApp("sb2", "id", "sec", transport=tr)
    assert app.call(("u", "p"), "GET", "/x") == {"a": 1}
    assert app.call(("u", "p"), "GET", "/x") == {"a": 2}
    assert sum("oauth/token" in c[1] for c in calls) == 1  # token cached
    with pytest.raises(ScError, match="Client ID or secret"):
        ScApp("sb2", "id", "sec", transport=fake([(302, "")])[0]).token("u", "p")
    with pytest.raises(ScError, match="Username or password"):
        ScApp("sb2", "id", "sec", transport=fake([(400, "")])[0]).token("u", "p")


def test_paused_blocks_writes_not_reads():
    tok = (200, json.dumps({"access_token": "T"}))
    app = ScApp("sb2", "id", "sec", transport=fake([tok, (200, "{}")])[0])
    app.paused = lambda: True
    with pytest.raises(ScError):
        app.call(("u", "p"), "POST", "/workorders", body={})
    assert app.call(("u", "p"), "GET", "/x") == {}


def test_secrets_encrypted_at_rest(tmp_path):
    s = Store(tmp_path)
    token = s.enc("hunter2")
    assert "hunter2" not in token and s.dec(token) == "hunter2"
    s.put("k", {"a": 1})
    assert s.get("k") == {"a": 1}


def test_cli_init_locks_environment(tmp_path, capsys):
    from sc_activity_agent.cli import main
    main(["--data-dir", str(tmp_path), "init", "--env", "sb2"])
    with pytest.raises(SystemExit):
        main(["--data-dir", str(tmp_path), "init", "--env", "prod"])
    main(["--data-dir", str(tmp_path), "status"])
    assert "env=sb2" in capsys.readouterr().out


def test_check_out_never_before_check_in_with_rejected_proposal():
    import random
    from sc_activity_agent.planner import build_plan
    for seed in range(300):
        plan = build_plan(random.Random(seed), 1_761_220_800, {"proposal_rate": 100, "proposal_approval": 0})
        by = {}
        for st in plan:
            if st["kind"] in ("check_in", "check_out"):
                by.setdefault(st["payload"]["visit"], {})[st["kind"]] = st["due_at"]
        assert all(v["check_in"] < v["check_out"] for v in by.values()), seed


def test_plan_follows_the_chosen_activity_days():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York")
    now = datetime(2026, 10, 26, 19, 44, tzinfo=tz).timestamp()
    for days in ([5, 6], [0, 1, 2, 3, 4, 5, 6], [2]):
        for seed in range(60):
            plan = planner.build_plan(random.Random(seed), now, {"proposal_rate": 40, "first_time_fix": 50, "days": days})
            assert all(datetime.fromtimestamp(s["due_at"], tz).weekday() in days for s in plan if s["kind"] != "create_wo"), (days, seed)


def test_steps_moved_to_the_window_start_do_not_all_land_on_the_opening_minute():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = "America/New_York"
    night = datetime(2026, 11, 7, 22, 0, tzinfo=ZoneInfo(tz)).timestamp()   # Saturday night, weekends on
    c = {"hours_start": 8, "hours_end": 17, "days": [0, 1, 2, 3, 4, 5, 6]}
    got = [planner._fit(night, 0, c, tz, random.Random(i)) for i in range(50)]
    start = datetime(2026, 11, 8, 8, 0, tzinfo=ZoneInfo(tz)).timestamp()
    assert all(start <= t <= start + 5400 for t in got) and len(set(got)) > 20


def test_every_step_falls_in_activity_hours_on_a_weekday():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York")
    # created Mon evening, Sat night, Sun noon and Wed morning
    for created in (datetime(2026, 10, 26, 19, 44), datetime(2026, 10, 24, 2, 0), datetime(2026, 10, 25, 12, 0), datetime(2026, 10, 28, 9, 0)):
        now = created.replace(tzinfo=tz).timestamp()
        for seed in range(150):
            plan = planner.build_plan(random.Random(seed), now, {"proposal_rate": 40, "first_time_fix": 50})
            times = [s["due_at"] for s in plan]
            assert times == sorted(times)
            for s in plan:
                d = datetime.fromtimestamp(s["due_at"], tz)
                assert d.weekday() < 5 and 8 <= d.hour + d.minute / 60 <= 17, (seed, s["kind"], d)
            ins = [s for s in plan if s["kind"] == "check_in"]
            outs = [s for s in plan if s["kind"] == "check_out"]
            assert all(o["due_at"] > i["due_at"] and datetime.fromtimestamp(o["due_at"], tz).date() == datetime.fromtimestamp(i["due_at"], tz).date()
                       for i, o in zip(ins, outs))


def test_bump_script_sets_every_version_file(tmp_path):
    import importlib.util
    import shutil
    from pathlib import Path

    from sc_activity_agent import __version__
    root = Path(__file__).parent.parent
    for name in ("sc_activity_agent/__init__.py",):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / name, tmp_path / name)
    spec = importlib.util.spec_from_file_location("bump_version", root / "scripts/bump_version.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.bump("9.8.7", tmp_path)
    assert '__version__ = "9.8.7"' in (tmp_path / "sc_activity_agent/__init__.py").read_text()


def test_update_banner_clears_once_the_running_version_catches_up(tmp_path):
    from sc_activity_agent import __version__, update
    from sc_activity_agent.store import Store
    s = Store(tmp_path)
    s.put("update_check", {"at": 1, "found": {"tag": "v99.0.0", "notes": ""}})
    assert update.pending(s)["tag"] == "v99.0.0"
    s.put("update_check", {"at": 1, "found": {"tag": "v" + __version__, "notes": ""}})
    assert update.pending(s) is None


def test_each_thread_gets_its_own_db_connection(tmp_path):
    import threading
    from sc_activity_agent.store import Store
    s = Store(tmp_path)
    errs = []

    def hammer(n):
        try:
            for i in range(200):
                s.put(f"k{n}", i)
                s.get(f"k{n}")
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=hammer, args=(n,)) for n in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs and s.get("k3") == 199


def test_emergency_plan_visits_within_hours_with_an_availability_exchange():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York")
    now = datetime(2026, 10, 28, 9, 0, tzinfo=tz).timestamp()   # Wednesday morning
    for seed in range(200):
        p = planner.build_plan(random.Random(seed), now, {"proposal_rate": 100, "late_checkin": 100}, eta=now + 3 * 3600)
        first_in = next(s for s in p if s["kind"] == "check_in")["due_at"]
        assert first_in - now <= 8 * 3600
        assert not any(s["kind"] == "proposal_create" for s in p)
        early = [s["kind"] for s in p if s["due_at"] < first_in]
        assert early[0] == "accept" and {"sub_note", "prov_note"} <= set(early)   # random notes may interleave
        d = datetime.fromtimestamp(first_in, tz)
        assert 8 <= d.hour + d.minute / 60 <= 17 and d.weekday() < 5


def test_eta_over_eight_hours_is_a_normal_plan_anchored_to_the_eta():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York")
    now = datetime(2026, 10, 28, 9, 0, tzinfo=tz).timestamp()
    eta = datetime(2026, 10, 30, 10, 0, tzinfo=tz).timestamp()
    for seed in range(100):
        p = planner.build_plan(random.Random(seed), now, {"proposal_rate": 0, "late_checkin": 0, "first_time_fix": 100}, eta=eta)
        assert next(s for s in p if s["kind"] == "check_in")["due_at"] >= eta


def test_emergency_hours_sets_the_threshold_and_zero_turns_it_off():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York")
    now = datetime(2026, 10, 28, 9, 0, tzinfo=tz).timestamp()
    eta = now + 20 * 3600
    kinds = lambda cfg: [s["kind"] for s in planner.build_plan(random.Random(1), now, {"proposal_rate": 100, **cfg}, eta=eta)]
    assert "proposal_create" in kinds({})                               # 20 h is over the 8 h default
    assert "proposal_create" not in kinds({"emergency_hours": 24})
    assert "proposal_create" in kinds({"emergency_hours": 0})


def test_emergency_threshold_is_inclusive():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime(2026, 10, 28, 9, 0, tzinfo=ZoneInfo("America/New_York")).timestamp()
    has = lambda secs: any(s["kind"] == "proposal_create" for s in planner.build_plan(random.Random(1), now, {"proposal_rate": 100, "emergency_hours": 8}, eta=now + secs))
    assert not has(8 * 3600) and has(8 * 3600 + 1)


def test_decline_plan_is_a_decline_then_a_cancel_and_nothing_else():
    for seed in range(50):
        p = planner.build_plan(random.Random(seed), NOW, {"decline": 100})
        assert [s["kind"] for s in p] == ["decline", "cancel"]
        assert p[1]["due_at"] - p[0]["due_at"] >= 86400 - 3600
    assert planner.build_plan(random.Random(1), NOW, {"decline": 0})[0]["kind"] == "accept"


def test_reschedule_moves_the_visit_later_than_the_original_date():
    n = 0
    for seed in range(200):
        p = planner.build_plan(random.Random(seed), NOW, {"reschedule": 100, "proposal_rate": 0, "late_checkin": 0})
        r = [s for s in p if s["kind"] == "reschedule"]
        if not r:
            continue
        n += 1
        pay, first_in = r[0]["payload"], next(s for s in p if s["kind"] == "check_in")["due_at"]
        assert pay["to"] > pay["from_ts"] and first_in >= pay["to"] - 1 and r[0]["due_at"] < pay["from_ts"]
    assert n > 100


def test_declined_plan_can_end_in_a_reassign_instead_of_a_cancel():
    for seed in range(10):
        p = planner.build_plan(random.Random(seed), NOW, {"decline": 100, "reassign": 100})
        assert [s["kind"] for s in p] == ["decline", "reassign"]
        assert planner.build_plan(random.Random(seed), NOW, {"decline": 100, "reassign": 0})[-1]["kind"] == "cancel"


def test_no_show_plan_accepts_then_never_checks_in_and_ends_in_a_reassign():
    for seed in range(20):
        p = planner.build_plan(random.Random(seed), NOW, {"no_show": 100, "proposal_rate": 0})
        kinds = [s["kind"] for s in p]
        assert "check_in" not in kinds and kinds[0] == "accept" and kinds[-2:] == ["sub_note", "reassign"]
        assert p[-2]["payload"]["situation"] == "noshow" and p[-1]["payload"]["cancel"] == "noshow_cancel"
        assert p[-1]["due_at"] > p[-2]["due_at"] > max(s["due_at"] for s in p[:-2])
    assert "no_show" in planner.DEFAULTS and planner.build_plan(random.Random(1), NOW, {})[-1]["kind"] != "reassign"


def test_rating_messages_name_the_wo_and_vary():
    ctx = dict(trade="PLUMBING", issue="Leak", equipment="Water Heater", location="ZW123", area="back room", sched_day="Monday", eta="9:00 AM", eta_end="11:00 AM")
    out = {content.note("subscriber", "unsatisfactory", {**ctx, "complaint": content.complaint(ctx, random.Random(i))}, random.Random(i)) for i in range(60)}
    assert len(out) > 15 and all("Water Heater" in t or "ZW123" in t for t in out)
    assert not any(w in t for t in out for w in ("{", "PLUMBING"))   # no raw slots, trade reads as plain text


def test_generic_issue_labels_are_not_quoted_in_notes():
    ctx = dict(trade="PLUMBING", issue="Other Issues", equipment="Water Heater", location="ZW123", area="back room", sched_day="Monday", eta="9:00 AM", eta_end="11:00 AM")
    for i in range(80):
        for sit in ("unsatisfactory", "low_stars"):
            assert "Other Issues" not in content.note("subscriber", sit, ctx, random.Random(i))


def test_b83_a_problem_with_no_category_id_is_kept_and_created_by_category_name():
    import json
    from pathlib import Path
    from sc_activity_agent import generator
    il = json.loads((Path(__file__).parent / "fixtures" / "issuelist.json").read_text())
    problems = [p for pt in il["ProblemTypes"] for it in pt["Items"] for p in it["Problems"]]
    problems[0].pop("CategoryId"); problems[1]["CategoryId"] = None; problems[2]["Category"] = {"Default": ""}
    got = generator.issues(il)
    assert len(got) == len([p for p in problems if p["Trade"]]) - 1   # only the one with no category name at all is dropped
    bare = [i for i in got if i["category_id"] is None]
    assert len(bare) == 2
    now = __import__("datetime").datetime(2026, 12, 1, 9)
    body = generator.payload(bare[0], {"subscriber_id": 1, "id": 2, "store_id": "S"}, 3, 4, now, now)
    assert "CategoryId" not in body and body["Category"] == bare[0]["category"]
    assert generator.payload({**bare[0], "category_id": 14349}, {"subscriber_id": 1, "id": 2, "store_id": "S"}, 3, 4, now, now)["CategoryId"] == 14349


def test_b151_rejected_login_is_not_tried_again_until_the_password_changes():
    tr, calls = fake([(400, "Object reference not set to an instance of an object.")])
    app = ScApp("sb2", "id", "sec", transport=tr)
    for _ in range(3):
        with pytest.raises(ScError, match="rejected"):
            app.token("u", "old")
    assert len(calls) == 1   # the hold answers the two later tries without a request
    tr2, calls2 = fake([(400, "x"), (200, '{"access_token": "t", "expires_in": 600}')])
    app = ScApp("sb2", "id", "sec", transport=tr2)
    with pytest.raises(ScError):
        app.token("u", "old")
    assert app.token("u", "new") == "t" and len(calls2) == 2   # a new password is tried at once


def test_no_strftime_codes_that_windows_rejects():
    """0.37.0 shipped `%-d` (no leading zero), fine on macOS and Linux and a ValueError on Windows; only CI on Windows saw it. `%-d`, `%e` and `%#d` are not portable."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parent.parent / "sc_activity_agent"
    bad = re.compile(r"%[-#][a-zA-Z]|strftime\([^)]*%e")
    hits = [f"{p.relative_to(root)}:{n}" for p in [*root.rglob("*.py"), *root.rglob("*.html")] for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if bad.search(line)]
    assert not hits, f"not portable to Windows, use f\"{{d:%b}} {{d.day}}\": {hits}"
