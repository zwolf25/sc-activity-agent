import json

from sc_activity_agent import loginwatch
from sc_activity_agent.client import ScError
from sc_activity_agent.store import Store

NOW = 1_761_220_800


class Fake:
    result = {}   # username -> exception to raise, else signs in

    def __init__(self, *a, **k):
        pass

    def token(self, name, pw):
        if name in Fake.result:
            raise Fake.result[name]
        return "t"


def setup(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.put("env", "sb2")
    s.db.execute("INSERT INTO connections VALUES(1,'subscriber','S','c',?,NULL)", (s.enc("sec"),))
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(1,1,'sub',?,'[]')", (s.enc("pw"),))
    s.db.execute("INSERT INTO users(id,conn_id,username,password,can_do) VALUES(2,1,'other',?,'[]')", (s.enc("pw"),))
    s.db.commit()
    Fake.result = {}
    monkeypatch.setattr(loginwatch, "ScApp", Fake)
    sent = []
    monkeypatch.setattr(loginwatch.Alerts, "send", lambda self, key, text, buttons=None, event=None: sent.append((key, text, event)) or True)
    return s, sent


def test_b151_daily_check_flags_a_dead_login_once_logs_it_and_clears_on_recovery(tmp_path, monkeypatch):
    s, sent = setup(tmp_path, monkeypatch)
    Fake.result = {"sub": ScError(400, "Username or password rejected", "token")}
    assert loginwatch.tick(s, lambda: NOW) == [("sub", "login rejected")]
    assert s.get("login_health")["sub"]["since"] == NOW and "other" not in s.get("login_health")
    assert len(sent) == 1 and sent[0][0] == "login_failed:sub" and sent[0][2] == "connection" and "sub" in sent[0][1]
    row = s.db.execute("SELECT user, action, path, http, detail FROM api_log WHERE action='login_check' AND user='sub'").fetchone()
    assert tuple(row) == ("sub", "login_check", "/oauth/token", 400, "Username or password rejected")
    assert loginwatch.tick(s, lambda: NOW + 3600) == []   # not again within a day
    assert loginwatch.tick(s, lambda: NOW + 86400 + 1) == [] and len(sent) == 1   # still dead: one alert, the row keeps its first-seen time
    assert s.get("login_health")["sub"]["since"] == NOW
    Fake.result = {}
    loginwatch.tick(s, lambda: NOW + 2 * 86400 + 2)
    assert s.get("login_health") == {}


def test_b151_network_failure_says_nothing_about_the_login(tmp_path, monkeypatch):
    s, sent = setup(tmp_path, monkeypatch)
    Fake.result = {"sub": ConnectionResetError("reset")}
    assert loginwatch.tick(s, lambda: NOW) == [] and not s.get("login_health") and not sent
    assert s.db.execute("SELECT COUNT(*) FROM api_log WHERE user='sub'").fetchone()[0] == 0
