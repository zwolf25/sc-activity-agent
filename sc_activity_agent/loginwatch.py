"""B-151: once a day every Subscriber and Provider login gets a fresh sign-in (the same call Check setup makes, read-only). A dead password then shows
as a Telegram alert and a Needs attention row the day it dies, not as a pile of failed steps later. State is the `login_health` setting."""
import time

from .alerts import Alerts
from .client import ScApp, ScError, is_network, login_rejected
from .hints import hint

EVERY = 86400


def tick(store, clock=time.time):
    """Loop piece. Returns log lines. A network failure says nothing about the login, so it changes nothing and is not retried until tomorrow's run."""
    now = clock()
    if now - store.get("login_check_at", 0) < EVERY:
        return []
    store.put("login_check_at", now)
    health, out = store.get("login_health") or {}, []
    for u in store.db.execute("SELECT u.username, u.password, c.side, c.client_id, c.client_secret FROM users u JOIN connections c ON c.id=u.conn_id").fetchall():
        name, http, why = u["username"], 200, ""
        try:
            ScApp(store.get("env"), u["client_id"], store.dec(u["client_secret"])).token(name, store.dec(u["password"]))
        except (ScError, OSError) as e:
            if is_network(e):
                continue
            http, why = getattr(e, "status", 0), ("Username or password rejected" if login_rejected(e) else str(e)[:160])
        store.log(role=u["side"], user=name, action="login_check", method="POST", path="/oauth/token", http=http, detail=why or None)
        was = health.get(name) or {}
        if not why:
            health.pop(name, None)
            continue
        health[name] = dict(since=was.get("since") or now, why=why)
        if not was:   # alert on the change, not every day it stays broken
            Alerts(store).send(f"login_failed:{name}", f"The login for {name} ({u['side']}) is rejected by ServiceChannel. {hint(why)}".strip(), event="connection")
            out.append((name, "login rejected"))
    store.put("login_health", health)
    return out
