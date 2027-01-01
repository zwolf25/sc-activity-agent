"""B-152: the Dashboard Needs attention panel. One row per thing that needs a person: a sentence and one link to the page that fixes it.
A row can be hidden: the saved signature of what was seen hides it until the signature changes (a new failure, a new pause).
The Dashboard shows the network-down and pause notices here instead of as page banners."""
import time

from .. import assets, caps

REFUSAL_SPIKE = 3   # refusals in the last 24 hours before the chip shows


def chips(store, db, blocked, when=str):
    """[dict(key, label, link, action, sig, bad)] for everything that needs a person now, worst first, hidden ones left out. `when` formats a timestamp."""
    out = []
    n, last = db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM steps WHERE state='failed'").fetchone()
    if n:
        out.append(dict(key="failed", label=f"{n} failed step{'s' if n > 1 else ''}", link="/errors", action="View errors", sig=f"{n}:{last}", bad=True))
    if blocked:
        out.append(dict(key="blocked", label=f"Check-in is blocked for {', '.join(blocked)} (error 804)", link="/setup", action="Get the request text", sig=",".join(blocked), bad=True))
    dead = sorted((store.get("login_health") or {}).items())
    if dead:
        out.append(dict(key="login", label=f"ServiceChannel rejects the login for {', '.join(n for n, _ in dead)}", link="/connections", action="Open Connections",
                        sig=",".join(f"{n}:{v['since']}" for n, v in dead), bad=True))
    if store.get("paused_at") is not None and not store.get("cap_hit"):   # a daily-limit pause keeps its own page banner and the limit row
        why = store.get("pause_why") or {}
        out.append(dict(key="paused", label=f"Paused by {why.get('by', 'someone')}, {when(why.get('at') or store.get('paused_at'))}", link="/settings", action="Open Settings", sig=str(why.get("at") or store.get("paused_at")), bad=False))
    if store.get("net_down"):
        out.append(dict(key="net", label=f"ServiceChannel has been unreachable since {when(store.get('net_down'))}. Steps wait and retry every minute", link="/audit?failed=1", action="View failed calls", sig=str(store.get("net_down")), bad=True))
    lim, use = caps.limits(store), caps.used(store)
    near = [f"{use[k]} of {lim[k]} {caps.LABELS[k]}" for k in caps.LABELS if lim[k] and use[k] >= 0.8 * lim[k]]
    if near:
        day = time.strftime("%Y-%m-%d")
        out.append(dict(key="limit", label="Daily limit near: " + "; ".join(near), link="/settings", action="Raise the limit", sig=day + str(len(near)), bad=False))
    r, rid = db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM refusal_log WHERE at>?", (time.time() - 86400,)).fetchone()
    if r >= REFUSAL_SPIKE:
        out.append(dict(key="refusals", label=f"{r} refusals in the last day", link="/errors", action="View refusals", sig=f"{r}:{rid}", bad=False))
    todo = assets.unseeded(store)
    if todo:
        out.append(dict(key="assets", label=f"{len(todo)} location{'s' if len(todo) > 1 else ''} with unseeded assets", link="/locations", action="Open Locations", sig=",".join(str(t[0]) for t in todo), bad=False))
    seen = store.get("attention_seen") or {}
    return sorted((c for c in out if seen.get(c["key"]) != c["sig"]), key=lambda c: not c["bad"])   # stable: bad first, then the listed order
