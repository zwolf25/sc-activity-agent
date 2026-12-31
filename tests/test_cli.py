import json

from sc_activity_agent.cli import main
from sc_activity_agent.engine import add_plan
from sc_activity_agent.store import Store


def test_inspect_commands_do_not_create_an_instance(tmp_path):
    """A mistyped --data-dir once made an empty instance, and `plan` then said the WO did not exist."""
    import pytest
    missing = tmp_path / "typo"
    for cmd in (["status"], ["get"], ["plan", "1"], ["pause"], ["backup"]):
        with pytest.raises(SystemExit) as e:
            main(["--data-dir", str(missing)] + cmd)
        assert "no agent instance" in str(e.value)
    assert not missing.exists()


def test_set_get_plan_and_step(tmp_path, capsys):
    d = str(tmp_path)
    Store(tmp_path)
    main(["--data-dir", d, "set", "behavior.proposal_rate", "25"])
    main(["--data-dir", d, "get", "behavior.proposal_rate"])
    assert "25" in capsys.readouterr().out
    s = Store(tmp_path)
    assert s.get("behavior")["proposal_rate"] == 25 and "proposal_rate" in s.get("changes")[-1]["what"]
    add_plan(s, "HQ-NYC", "HVAC", 5001, [{"kind": "accept", "due_at": 1.0, "payload": {}}], {}, 1.0)
    main(["--data-dir", d, "plan", "5001"])
    assert "accept" in capsys.readouterr().out
    main(["--data-dir", d, "step", "1", "due", "+2h"])
    assert Store(tmp_path).db.execute("SELECT due_at FROM steps").fetchone()[0] > 7000
    main(["--data-dir", d, "step", "1", "skip"])
    assert Store(tmp_path).db.execute("SELECT state FROM steps").fetchone()[0] == "skipped"


def test_run_loop_uses_only_names_it_defines():
    """The status watch once went dead because its import landed in the wrong function; nothing exercised the loop."""
    import ast
    import builtins
    import inspect
    from sc_activity_agent import cli
    tree = ast.parse(inspect.getsource(cli.cmd_run))
    defined = set(dir(builtins)) | set(vars(cli))
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            defined.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            defined |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, ast.arg):
            defined.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            defined.add(n.name)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert used <= defined, used - defined


def test_keep_awake_follows_the_setting(tmp_path, monkeypatch):
    from sc_activity_agent import awake
    started = []

    class P:
        def __init__(self, cmd): started.append(cmd); self.dead = False
        def poll(self): return 1 if self.dead else None
        def terminate(self): self.dead = True
    monkeypatch.setattr(awake.subprocess, "Popen", P)
    monkeypatch.setattr(awake.sys, "platform", "darwin")
    s = Store(tmp_path)
    p = awake.sync(s, None)
    assert started[0][:2] == ["caffeinate", "-i"] and awake.sync(s, p) is p and len(started) == 1   # on by default, not restarted
    s.put("keep_awake", False)
    assert awake.sync(s, p) is None and p.dead
    monkeypatch.setattr(awake.sys, "platform", "win32")
    s.put("keep_awake", True)
    assert awake.sync(s, None) is None and len(started) == 1


def test_second_agent_on_the_same_data_folder_is_refused(tmp_path):
    from sc_activity_agent.launcher import lock_data_dir
    first = lock_data_dir(tmp_path)
    assert first is not None
    assert lock_data_dir(tmp_path) is None   # a second agent (launcher plus login job) must not run
    first.close()
    assert lock_data_dir(tmp_path) is not None


def test_sweep_in_thread_runs_one_at_a_time_and_logs_errors(tmp_path, monkeypatch, capsys):
    import threading

    from sc_activity_agent import cleanup, cli
    from sc_activity_agent.store import Store
    s = Store(tmp_path)
    gate, calls = threading.Event(), []

    def slow(store, rt):
        calls.append(1)
        gate.wait(5)
        raise RuntimeError("boom")
    monkeypatch.setattr(cleanup, "sweep", slow)
    cli._sweep = None
    cli.sweep_in_thread(s, None)
    cli.sweep_in_thread(s, None)   # first one still running: no second thread
    gate.set()
    cli._sweep.join(5)
    assert calls == [1] and "cleanup sweep error: RuntimeError: boom" in capsys.readouterr().out


def test_pickup_in_thread_runs_pickup_then_pm_once_at_a_time(tmp_path, monkeypatch, capsys):
    import threading

    from sc_activity_agent import cli, pickup, pm
    from sc_activity_agent.store import Store
    s = Store(tmp_path)
    gate, order = threading.Event(), []

    def slow_pickup(store, rt, creator):
        order.append("pickup")
        gate.wait(5)
        return [("1", "planned")]

    def boom_pm(store, rt, creator):
        order.append("pm")
        raise RuntimeError("boom")
    monkeypatch.setattr(pickup, "tick", slow_pickup)
    monkeypatch.setattr(pm, "tick", boom_pm)
    cli._pickup = None
    assert cli.pickup_in_thread(s, None, None) == []
    cli.pickup_in_thread(s, None, None)   # first one still running: no second thread
    gate.set()
    cli._pickup.join(5)
    out = capsys.readouterr().out
    assert order == ["pickup", "pm"] and "pickup 1: planned" in out and "pm loop error: RuntimeError: boom" in out
