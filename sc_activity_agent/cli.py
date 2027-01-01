"""agent init|status|tick|run|pause|resume. The environment is chosen once at init and then locked."""
import argparse
import os
import sys
import threading
import time
from pathlib import Path

from . import __version__, assets, awake
from .store import Store

DEFAULT_PORT = {"prod": 8080, "sb2": 8081}


def data_dir(args):
    return Path(args.data_dir or os.environ.get("SC_AGENT_DATA") or Path.home() / ".sc-activity-agent")


def cmd_init(args, store):
    cur = store.get("env")
    if cur and cur != args.env:
        sys.exit(f"This data dir is locked to {cur}. Use a new --data-dir for {args.env}.")
    store.put("env", args.env)
    store.put("port", args.port or DEFAULT_PORT[args.env])
    print(f"Initialized {args.env} instance in {store.dir}\nNext: agent run, then open http://127.0.0.1:{store.get('port')} to finish setup.")


def cmd_status(args, store):
    now = time.time()
    q = lambda sql, *a: store.db.execute(sql, a).fetchone()[0]
    print(f"agent {__version__}  env={store.get('env')}  paused={store.get('paused_at') is not None}")
    why = store.get("pause_why")
    if why and store.get("paused_at") is not None:
        print(f"paused by {why['by']} at {time.strftime('%Y-%m-%d %H:%M', time.localtime(why['at']))}")
    print(f"WOs active={q('SELECT COUNT(*) FROM work_orders WHERE state=?', 'active')}  "
          f"steps pending={q('SELECT COUNT(*) FROM steps WHERE state=?', 'pending')}  "
          f"failed={q('SELECT COUNT(*) FROM steps WHERE state=?', 'failed')}  "
          f"calls last hour={store.count_calls_since(now - 3600)}")


_sweep = None


def sweep_in_thread(store, rt):
    """The daily sweep makes two API calls per work order at ~15 calls/min, so it must not block the step loop.
    One at a time: a slow sweep must not pile up a thread and a connection on every loop pass."""
    global _sweep
    import threading

    from . import cleanup
    if _sweep is not None and _sweep.is_alive():
        return []

    def go():
        try:
            print(time.strftime("%H:%M:%S"), "cleanup sweep:", cleanup.sweep(store, rt))
        except Exception as e:  # noqa: BLE001
            print(time.strftime("%H:%M:%S"), f"cleanup sweep error: {type(e).__name__}: {e}")
        finally:
            store.settle("cleanup sweep")
    _sweep = threading.Thread(target=go, daemon=True)
    _sweep.start()
    return []


_pickup = None


def pickup_in_thread(store, rt, creator):
    """B-153: the hourly pickup and PM passes make about a dozen API calls at ~15 calls/min, so they run off the step loop.
    One thread at a time (pickup, then PM, which share the call budget); a slow pass is not started twice."""
    global _pickup
    import threading

    from . import pickup, pm
    if _pickup is not None and _pickup.is_alive():
        return []

    def go():
        for name, tick in (("pickup", pickup.tick), ("pm", pm.tick)):
            try:
                for key, outcome in tick(store, rt, creator):
                    print(time.strftime("%H:%M:%S"), f"{name} {key}: {outcome}")
            except Exception as e:  # noqa: BLE001
                print(time.strftime("%H:%M:%S"), f"{name} loop error: {type(e).__name__}: {e}")
            finally:
                store.settle(f"loop piece {name}")
    _pickup = threading.Thread(target=go, daemon=True)
    _pickup.start()
    return []


def cmd_cleanup(args, store):
    from . import cleanup
    _, rt = build_engine(store, with_rt=True)
    if args.days:
        store.put("cleanup", {**cleanup.settings(store), "days": args.days})
    if args.run and args.auto:
        s = cleanup.now(store, rt)
        print(f"cancelled {s['cancelled']}, finishing {s.get('finished', 0)}, skipped {s['skipped']}, errors {len(s['errors'])}")
        return
    r = cleanup.preview(store, rt)
    if args.limit:
        r = {**r, "items": r["items"][:args.limit]}
    for i in r["items"]:
        print(f"{i['id']}  {i['location']}  {i['status']}  {i['updated'][:10]}  {i['trade']}  {i['provider']}")
    print(f"{len(r['items'])} work order(s) idle {r['days']}+ days; {r['protected']} skipped for label '{r['protect']}'")
    if args.run and r["items"]:
        if args.limit:
            store.put("cleanup_preview", {**r, "items": r["items"][:args.limit]})
        s = cleanup.run(store, rt, finish=args.finish)
        print(f"cancelled {s['cancelled']}, finishing {s.get('finished', 0)}, skipped {s['skipped']}, errors {len(s['errors'])}")
        for e in s["errors"]:
            print("  " + e)
    elif r["items"]:
        print("Preview only. Add --run to cancel them.")


def cmd_backup(args, store):
    from . import update
    if args.name:
        try:
            print(f"Restored {args.name}. The database it replaced is saved as {update.restore(store, args.name).name}.")
        except (FileNotFoundError, RuntimeError) as e:
            sys.exit(str(e) if isinstance(e, RuntimeError) else f"No such backup: {args.name}")
    else:
        print(update.backup(store).name)
    for n, size, ts in update.backups(store)[:10]:
        print(f"  {n}  {size // 1024} KB  {time.strftime('%Y-%m-%d %H:%M', time.localtime(ts))}")


def build_engine(store, with_rt=False):
    import random

    from .client import ScApp
    from .engine import Engine
    from .handlers import Runtime, make_handlers
    env = store.get("env") or sys.exit("Run `agent init --env prod|sb2` first.")

    class Apps(dict):
        """One ScApp per connection id, built on first use so connections added in the console work without a restart."""
        def __missing__(self, cid):
            c = store.db.execute("SELECT * FROM connections WHERE id=?", (cid,)).fetchone()
            if not c:
                raise KeyError(cid)
            app = ScApp(env, c["client_id"], store.dec(c["client_secret"]), store=store, role=c["side"])
            app.paused = lambda: store.get("paused_at") is not None
            self[cid] = app
            return app
    apps = Apps()
    rt = Runtime(store, apps, random.Random())
    engine = Engine(store, make_handlers(rt))
    engine.rotate = rt.rotate_user
    return (engine, rt) if with_rt else engine


def cmd_tick(args, store):
    print(build_engine(store).tick())


def free_port(start=8080):
    import socket
    for p in range(start, start + 50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)):
                return p
    sys.exit("No free port found.")


def cmd_run(args, store):
    sys.stdout.reconfigure(line_buffering=True)   # a log that is killed mid-run must still show its last lines
    from .launcher import lock_data_dir
    lock = lock_data_dir(store.dir)   # kept open for the life of the process
    if lock is None:   # the launcher and Start at login can both start an agent; two would run every step twice
        sys.exit(f"Another agent already runs on {store.dir}. Exiting.")
    from .handlers import watch
    engine, rt = build_engine(store, with_rt=True)
    if not args.no_ui:
        import threading

        import uvicorn

        from .web.app import create_app
        port = store.get("port")
        threading.Thread(target=uvicorn.run, args=(create_app(store, engine, rt),),
                         kwargs={"host": "127.0.0.1", "port": port, "log_level": "warning"}, daemon=True).start()
        print(f"Console: http://127.0.0.1:{port}")
    from . import caps, demo_cleanup, loginwatch, smoke, tidy, update
    from . import cleanup
    from .creator import Creator
    creator = Creator(store, rt, rt.rng)
    from .alerts import Alerts
    threading.Thread(target=Alerts(store).poll_forever, args=(engine, rt), daemon=True).start()   # Telegram button taps
    (store.dir / "agent.pid").write_text(str(os.getpid()))
    print(f"agent {__version__} running ({store.get('env')}). Ctrl+C to stop.")
    caffeinate = None
    try:
        while True:
            caffeinate = awake.sync(store, caffeinate)
            engine.paused_at = store.get("paused_at")
            # one failing piece must not stop the others, or the whole agent
            for name, fn in (("limits", lambda: caps.check(store)), ("tidy", lambda: tidy.tick(store)), ("login check", lambda: loginwatch.tick(store)), ("update pause", lambda: update.recover(store, engine)), ("step", engine.tick), ("update", lambda: (update.check(store), [])[1]),
                             ("create", creator.tick), ("watch", lambda: watch(store, rt)), ("pickup and PM", lambda: pickup_in_thread(store, rt, creator)),
                             ("cleanup", lambda: sweep_in_thread(store, rt)), ("demo cleanup", lambda: demo_cleanup.tick(store, rt, engine)),
                             ("smoke", lambda: smoke.tick(store, engine, rt))):
                try:
                    for key, outcome in fn():
                        print(time.strftime("%H:%M:%S"), f"{name} {key}: {outcome}")
                except Exception as e:  # noqa: BLE001
                    print(time.strftime("%H:%M:%S"), f"{name} loop error: {type(e).__name__}: {e}")
                finally:
                    store.settle(f"loop piece {name}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass


def cmd_pause(args, store):
    build_engine(store).pause("command line")
    print("Paused. Writes are blocked until `agent resume`.")


def cmd_resume(args, store):
    build_engine(store).resume(store.get("resume_policy", "catch_up"))
    print("Resumed.")


def cmd_update(args, store):
    from . import update
    found = update.check(store, force=True)
    if not found:
        return print(f"Up to date ({__version__}).")
    print(f"Update available: {found['tag']}\n{found['notes']}")
    if not args.yes and input("Install now? Work orders are paused during the update. [y/N] ").lower() != "y":
        return
    ok, msg = update.apply(store, found["tag"])
    print(msg)
    sys.exit(0 if ok else 1)


def cmd_open(args, store):
    """Start the agent if its port is closed, then open the console in the browser."""
    import webbrowser

    from .launcher import alert, ensure_running
    port = store.get("port") or sys.exit("Run `agent init --env prod|sb2` first.")
    if not ensure_running(store.dir, port):
        alert(f"The agent did not start. Details are in {store.dir / 'agent.log'}")
        sys.exit(1)
    webbrowser.open(f"http://127.0.0.1:{port}")


def cmd_install_app(args, store):
    from .launcher import install
    print("Launcher created:", install(store.dir, store.get("env") or sys.exit("Run `agent init` first.")))


def cmd_login(args, store):
    from . import autostart
    env = store.get("env") or sys.exit("Run `agent init --env prod|sb2` first.")
    if args.state == "off":
        autostart.disable(store.dir, env)
        print("Start at login: off.")
    elif args.state == "on":
        print("Start at login: on ->", autostart.enable(store.dir, env))
    else:
        print("Start at login:", "on" if autostart.enabled(store.dir, env) else "off")


def _change(store, what):
    """Keep the last 50 changes made through the command line (by the user or by the assistant on their behalf)."""
    log = store.get("changes", [])[-49:]
    log.append({"at": time.time(), "what": what})
    store.put("changes", log)


def masked(v, key=""):
    """B-72: secrets never print. An encrypted value (Fernet text) or a key named token, secret or password shows as ***."""
    import re
    if isinstance(v, dict):
        return {k: masked(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [masked(x, key) for x in v]
    return "***" if isinstance(v, str) and v and (v.startswith("gAAAA") or re.search("token|secret|password", key, re.I)) else v


def cmd_get(args, store):
    """agent get [key[.path]]: show settings."""
    import json
    if not args.key:
        rows = {r["key"]: json.loads(r["value"]) for r in store.db.execute("SELECT * FROM settings ORDER BY key")}
        rows = {k: v for k, v in rows.items() if k not in ("create_slots", "gaps", "header_ids", "changes", "rank1")}
        return print(json.dumps(masked(rows), indent=1))
    top, *path = args.key.split(".")
    v = store.get(top)
    for k in path:
        v = v[k]
    print(json.dumps(masked(v, top), indent=1))


def cmd_set(args, store):
    """agent set behavior.proposal_rate 10: change one setting. The value is JSON (10, 0.5, true, "text"). Running agents pick it up on the next tick."""
    import json
    top, *path = args.key.split(".")
    cur = store.get(top, {} if path else None)
    new = json.loads(args.value)
    if path:
        node = cur
        for k in path[:-1]:
            node = node.setdefault(k, {})
        old = node.get(path[-1])
        node[path[-1]] = new
    else:
        old, cur = cur, new
    store.put(top, cur)
    _change(store, f"set {args.key}: {old!r} -> {new!r}")
    print(f"{args.key}: {old!r} -> {new!r}")


def cmd_plan(args, store):
    """agent plan <WO id>: list a work order's steps."""
    import datetime as dt
    wo = store.db.execute("SELECT * FROM work_orders WHERE sc_id=?", (args.wo,)).fetchone() or sys.exit("No such work order.")
    print(f"WO {wo['sc_id']} {wo['location']} {wo['trade']} state={wo['state']}")
    import json

    from .status import link_text
    if link := link_text(json.loads(wo["ctx"])):
        print(f"  linked: {link}")
    for st in store.db.execute("SELECT * FROM steps WHERE wo_id=? ORDER BY seq", (wo["id"],)):
        due = dt.datetime.fromtimestamp(st["due_at"]).strftime("%a %m-%d %H:%M")
        print(f"  step {st['id']:>4}  {st['seq']:>2} {st['kind']:<16} {st['state']:<8} due {due}" + (f"  {st['error'][:80]}" if st["error"] else ""))


def cmd_step(args, store):
    """agent step <step id> retry | skip | due <+30m|+2h|+1d|epoch>."""
    st = store.db.execute("SELECT * FROM steps WHERE id=?", (args.step,)).fetchone() or sys.exit("No such step.")
    if args.action == "skip":
        store.db.execute("UPDATE steps SET state='skipped' WHERE id=?", (st["id"],))
    elif args.action == "retry":
        store.db.execute("UPDATE steps SET state='pending', attempts=0, error=NULL, due_at=? WHERE id=?", (time.time(), st["id"]))
    else:
        v = args.value or sys.exit("due needs a value like +30m, +2h, +1d or an epoch time.")
        due = time.time() + int(v[1:-1]) * {"m": 60, "h": 3600, "d": 86400}[v[-1]] if v.startswith("+") else float(v)
        store.db.execute("UPDATE steps SET due_at=?, state='pending' WHERE id=?", (due, st["id"]))
    store.db.commit()
    _change(store, f"step {st['id']} ({st['kind']}): {args.action} {args.value or ''}".strip())
    print("OK")


def main(argv=None):
    p = argparse.ArgumentParser(prog="agent")
    p.add_argument("--data-dir")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--env", choices=["prod", "sb2"], required=True)
    i.add_argument("--port", type=int)
    r = sub.add_parser("run")
    r.add_argument("--interval", type=int, default=30)
    r.add_argument("--no-ui", action="store_true")
    u = sub.add_parser("update", help="check GitHub Releases and install the latest version")
    u.add_argument("--yes", action="store_true")
    sub.add_parser("open", help="start the agent if needed and open the console")
    sub.add_parser("install-app", help="create a double-clickable launcher with an icon")
    lg = sub.add_parser("login", help="start at login: on | off | status")
    lg.add_argument("state", choices=["on", "off", "status"], nargs="?", default="status")
    g = sub.add_parser("get", help="show settings")
    g.add_argument("key", nargs="?")
    st = sub.add_parser("set", help="change a setting, for example: set behavior.proposal_rate 10")
    st.add_argument("key")
    st.add_argument("value")
    pl = sub.add_parser("plan", help="list a work order's steps")
    pl.add_argument("wo", type=int)
    sp = sub.add_parser("step", help="retry, skip or reschedule one step")
    sp.add_argument("step", type=int)
    sp.add_argument("action", choices=["retry", "skip", "due"])
    sp.add_argument("value", nargs="?")
    cl = sub.add_parser("cleanup", help="list old work orders the agent did not create; --run cancels them")
    cl.add_argument("--days", type=int)
    cl.add_argument("--run", action="store_true")
    cl.add_argument("--auto", action="store_true", help="with --run: select every idle WO without listing them first; follows the daily choice")
    cl.add_argument("--limit", type=int, help="act on only the oldest N idle WOs (testing; the list shows all)")
    cl.add_argument("--finish", action="store_true", help="with --run: give WOs held by our providers a finishing plan instead of cancelling")
    bk = sub.add_parser("backup", help="back up the database now and list backups; give a backup name to restore it (agent stopped)")
    bk.add_argument("name", nargs="?")
    for n in ("status", "tick", "pause", "resume"):
        sub.add_parser(n)
    assets.add_parser(sub)
    args = p.parse_args(argv)
    cmd_fn = {"init": cmd_init, "status": cmd_status, "tick": cmd_tick, "run": cmd_run,
              "pause": cmd_pause, "resume": cmd_resume, "login": cmd_login, "update": cmd_update, "open": cmd_open, "install-app": cmd_install_app,
              "get": cmd_get, "set": cmd_set, "plan": cmd_plan, "step": cmd_step, "cleanup": cmd_cleanup, "backup": cmd_backup,
              "assets": lambda a, s: assets.cmd(a, s)}[args.cmd]
    d = data_dir(args)
    if args.cmd not in ("init", "run", "open", "install-app") and not (d / "agent.db").exists():
        # Store() would create the folder, key and an empty database at any mistyped path.
        sys.exit(f"no agent instance at {d} (check --data-dir, or run `agent init` first)")
    cmd_fn(args, Store(d))


if __name__ == "__main__":
    main()
