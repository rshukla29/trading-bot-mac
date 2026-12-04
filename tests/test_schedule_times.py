"""Report and server times on the Rules tab (schedule_times.py)."""
import json
from datetime import datetime, time

import pytest

from tradingbot import rules, schedule_times as T

CFG = {"days": ["Monday"], "tasks": [
    {"name": "SnapshotPremarketBot", "ny": "08:00", "script": "a.ps1"},
    {"name": "BotControlServer", "ny": "08:00", "script": "b.ps1", "at_logon": True},
    {"name": "ORBTradingBot", "ny": "09:30", "script": "c.ps1"},
    {"name": "SnapshotPostmarketBot", "ny": "16:30", "script": "d.ps1"},
]}
GOOD = {"report_start": "07:30", "report_stop": "16:40", "server_start": "07:00", "server_stop": "20:00"}


def test_defaults_come_from_schedule_json():
    assert T.defaults(CFG) == {"report_start": "08:00", "report_stop": "16:30",
                               "server_start": "08:00", "server_stop": "18:00"}
    assert T.defaults() == T.defaults(T.load_schedule())   # the real file has every task


@pytest.mark.parametrize("key,value,msg", [
    ("report_start", "9:40", "from 04:00 to 09:25"),       # after the open
    ("report_stop", "16:00", "from 16:05 to 16:45"),       # before the close
    ("report_stop", "17:00", "from 16:05 to 16:45"),       # after the daily review
    ("server_start", "noon", "Enter a time"),
    ("server_stop", "23:45", "from 16:05 to 23:30"),
])
def test_each_time_has_a_range(key, value, msg):
    assert msg in T.check({**GOOD, key: value})[key]


def test_good_times_pass_and_short_hours_are_padded():
    assert T.check(GOOD) == {}
    assert T.normalize({"report_start": "7:30", "x": "bad"}) == {"report_start": "07:30", "x": "bad"}


def test_effective_uses_saved_times_and_falls_back_on_bad_ones():
    vals, probs = T.effective({"times": {"report_start": "07:30", "server_stop": "23:59"}}, CFG)
    assert vals["report_start"] == "07:30" and vals["server_stop"] == "18:00"
    assert len(probs) == 1 and "server stops" in probs[0]
    assert T.effective({}, CFG) == (T.defaults(CFG), [])


def test_plan_puts_the_times_into_the_schedule():
    plan = T.plan(CFG, {"times": GOOD})
    ny = {t["name"]: t["ny"] for t in plan["tasks"]}
    assert ny == {"SnapshotPremarketBot": "07:30", "BotControlServer": "07:00", "ORBTradingBot": "09:30",
                  "SnapshotPostmarketBot": "16:40"}
    assert CFG["tasks"][0]["ny"] == "08:00"                  # the original isn't changed


def test_changed_tasks_names_only_scheduled_jobs():
    base = T.defaults(CFG)
    assert T.changed_tasks(base, {**base, "server_stop": "20:00"}) == []       # the server reads it itself
    assert T.changed_tasks(base, {**base, "report_start": "07:00", "server_start": "07:00"}) == \
        ["SnapshotPremarketBot", "BotControlServer"]


def test_command_line(capsys):
    assert T.main(["server"]) == 0 and capsys.readouterr().out.strip() == "08:00 18:00"
    assert T.main(["tasks"]) == 0
    tasks = json.loads(capsys.readouterr().out)
    assert {t["name"] for t in tasks} >= {"SnapshotPremarketBot", "BotControlServer"}


# ---------------------------------------------------------------- saved with the rules

def _body(**times):
    return {"capital": None, "strategies": {}, "times": times}


def test_saved_in_the_rules_file_and_logged():
    data, lines = rules.save(_body(report_start="07:30", server_stop="20:00"))
    assert data["times"] == {"report_start": "07:30", "server_stop": "20:00"}   # only what differs
    assert "Morning report: 08:00 → 07:30 New York" in lines and "Server stops: 18:00 → 20:00 New York" in lines
    p = rules.payload()
    assert p["times"]["values"]["report_start"] == "07:30" and p["times"]["defaults"]["report_start"] == "08:00"
    assert [f["key"] for f in p["times"]["fields"]] == T.KEYS


def test_saving_rules_without_times_keeps_the_saved_times():
    rules.save(_body(report_start="07:30"))
    data, _ = rules.save({"capital": None, "strategies": {}})
    assert data["times"] == {"report_start": "07:30"}


def test_a_bad_time_isnt_saved():
    with pytest.raises(ValueError) as e:
        rules.save(_body(server_start="10:00"))
    assert "server_start" in json.loads(str(e.value))["problems"]["_times"]
    assert T.effective()[0]["server_start"] == "08:00"


# ---------------------------------------------------------------- the control server

def test_saving_a_new_time_reregisters_just_those_jobs(monkeypatch):
    from tradingbot import run_control_server as srv
    done = []
    monkeypatch.setattr(srv, "reregister", lambda names: done.append(names))
    _, msg = srv.apply_rules(_body(report_stop="16:40", server_stop="19:00"))
    assert done == [["SnapshotPostmarketBot"]]
    assert "next run" in msg and "next start" in msg
    done.clear()
    _, msg = srv.apply_rules(_body(report_stop="16:40", server_stop="19:00"))
    assert done == [] and msg == "Nothing changed."


def test_a_failed_reregister_says_what_to_do(monkeypatch):
    from tradingbot import run_control_server as srv

    def boom(names):
        raise RuntimeError("access denied")
    monkeypatch.setattr(srv, "reregister", boom)
    _, msg = srv.apply_rules(_body(report_start="07:00"))
    assert "access denied" in msg and "old times still apply" in msg


def test_server_hours_and_schedule_check_follow_the_saved_times(monkeypatch):
    from tradingbot import run_control_server as srv
    monkeypatch.setattr(srv, "reregister", lambda names: None)
    srv.apply_rules(_body(server_start="07:00", server_stop="20:00", report_start="07:15"))
    assert srv.in_service_hours(datetime(2026, 12, 2, 7, 0, tzinfo=srv.ET))
    assert srv.in_service_hours(datetime(2026, 12, 2, 19, 59, tzinfo=srv.ET))
    assert not srv.in_service_hours(datetime(2026, 12, 2, 20, 0, tzinfo=srv.ET))
    ny = {t["name"]: t["ny"] for t in srv.schedule()}
    assert ny["SnapshotPremarketBot"] == "07:15" and ny["BotControlServer"] == "07:00"


def test_windows_scripts_read_the_times():
    scripts = T.SCHEDULE.parent
    if not (scripts / "register_tasks.ps1").exists():
        pytest.skip("Windows scripts only")
    reg = (scripts / "register_tasks.ps1").read_text(encoding="utf-8")
    assert "param([string[]]$Only)" in reg and "tradingbot.schedule_times tasks" in reg
    assert "$tasks = $cfg.tasks" in reg            # falls back to schedule.json's own times
    for name in ("run_control_server.ps1", "update.ps1"):
        assert "tradingbot.schedule_times server" in (scripts / name).read_text(encoding="utf-8"), name


def test_a_schedule_without_the_report_jobs_still_keeps_saved_times():
    cfg = {"days": ["Monday"], "tasks": [{"name": "BotControlServer", "ny": "08:00"}]}
    assert T.defaults(cfg)["report_stop"] == "16:30"
    vals, probs = T.effective({"times": {"server_start": "07:15"}}, cfg)
    assert vals["server_start"] == "07:15" and probs == []
