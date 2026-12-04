"""Start and stop times for the reports and the control server, set on the
Rules tab (saved under "times" in data/rules.json, next to the rules).

  Morning report  SnapshotPremarketBot's time            (default from schedule.json)
  Evening report  SnapshotPostmarketBot's time           (default from schedule.json)
  Server starts   BotControlServer's time                (default from schedule.json)
  Server stops    when the control server shuts itself   (default 18:00)

All New York time. A change takes effect from the next run: saving re-registers
the scheduled jobs, and the server reads its hours each time it starts.

    python -m tradingbot.schedule_times tasks    # schedule.json's tasks with these times (JSON)
    python -m tradingbot.schedule_times server   # "HH:MM HH:MM": the server's start and stop
"""
from __future__ import annotations

import copy
import json
import sys
from datetime import time
from pathlib import Path

SCHEDULE = Path(__file__).resolve().parents[2] / "scripts" / "schedule.json"
SERVER_TASK = "BotControlServer"
SERVER_STOP_DEFAULT = "18:00"

# lo/hi: the allowed range. The evening report must finish before the 4:50pm
# daily review, which reads the account value it records.
FIELDS = [
    dict(key="report_start", label="Morning report", task="SnapshotPremarketBot", default="08:00", lo="04:00", hi="09:25",
         hint="The pre-market snapshot. Before the 9:30am open."),
    dict(key="report_stop", label="Evening report", task="SnapshotPostmarketBot", default="16:30", lo="16:05", hi="16:45",
         hint="The post-market snapshot. After the 4pm close and before the 4:50pm daily review, which uses it."),
    dict(key="server_start", label="Server starts", task=SERVER_TASK, default="08:00", lo="04:00", hi="09:25",
         hint="The dashboard's control server (Start / Pause / Stop buttons). Before the 9:30am open."),
    dict(key="server_stop", label="Server stops", task=None, default=SERVER_STOP_DEFAULT, lo="16:05", hi="23:30",
         hint="After the 4pm close, so the buttons work all day."),
]
KEYS = [f["key"] for f in FIELDS]


def _hm(s) -> time | None:
    """'HH:MM' -> time, or None when it isn't one."""
    try:
        h, m = str(s).split(":")
        if len(h) not in (1, 2) or len(m) != 2:
            return None
        return time(int(h), int(m))
    except (ValueError, TypeError):
        return None


def _fmt(t: time) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


def load_schedule(path: Path = SCHEDULE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def defaults(cfg: dict | None = None) -> dict[str, str]:
    """The times schedule.json gives (each field's own default for a job
    that isn't in it, and for the server's stop)."""
    cfg = cfg or load_schedule()
    by_name = {t["name"]: t["ny"] for t in cfg["tasks"]}
    return {f["key"]: by_name.get(f["task"], f["default"]) for f in FIELDS}


def check(vals: dict) -> dict[str, str]:
    """Problems by key ({} when every time is fine)."""
    errs = {}
    for f in FIELDS:
        t = _hm(vals.get(f["key"]))
        if t is None:
            errs[f["key"]] = "Enter a time, like 08:00."
        elif not _hm(f["lo"]) <= t <= _hm(f["hi"]):
            errs[f["key"]] = f"Use a time from {f['lo']} to {f['hi']} (New York)."
    if not errs and _hm(vals["server_stop"]) <= _hm(vals["server_start"]):
        errs["server_stop"] = "The server must stop after it starts."
    return errs


def normalize(vals: dict) -> dict[str, str]:
    """'8:00' -> '08:00' for every key that is a time."""
    return {k: (_fmt(_hm(v)) if _hm(v) else v) for k, v in vals.items()}


def effective(data: dict | None = None, cfg: dict | None = None) -> tuple[dict[str, str], list[str]]:
    """(the times in use, problems). `data` is the rules file; a saved time
    that fails its check falls back to the default and is listed."""
    if data is None:
        from tradingbot import rules
        try:
            data = rules.read_file()
        except ValueError:
            data = {}
    base = defaults(cfg)
    saved = data.get("times") if isinstance(data.get("times"), dict) else {}
    vals = normalize({**base, **{k: v for k, v in saved.items() if k in base}})
    problems = []
    errs = check(vals)
    for k, msg in errs.items():
        label = next(f["label"] for f in FIELDS if f["key"] == k)
        problems.append(f"Times, {label.lower()}: {msg} Using the default.")
    if errs:
        vals = {k: base[k] if k in errs else v for k, v in vals.items()}
        if check(vals):            # still clashing (server stop vs start): all defaults
            vals = dict(base)
    return vals, problems


def plan(cfg: dict | None = None, data: dict | None = None) -> dict:
    """schedule.json with the Rules tab's times put in."""
    cfg = copy.deepcopy(cfg or load_schedule())
    vals, _ = effective(data, cfg)
    want = {f["task"]: vals[f["key"]] for f in FIELDS if f["task"]}
    for t in cfg["tasks"]:
        if t["name"] in want:
            t["ny"] = want[t["name"]]
    return cfg


def server_window(data: dict | None = None) -> tuple[time, time]:
    """(start, stop) of the control server's hours, New York."""
    vals, _ = effective(data)
    return _hm(vals["server_start"]), _hm(vals["server_stop"])


def changed_tasks(old: dict, new: dict) -> list[str]:
    """Scheduled jobs whose time differs between two sets of times."""
    return [f["task"] for f in FIELDS if f["task"] and old.get(f["key"]) != new.get(f["key"])]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    what = argv[0] if argv else "tasks"
    if what == "tasks":
        print(json.dumps(plan()["tasks"]))
    elif what == "server":
        start, stop = server_window()
        print(f"{_fmt(start)} {_fmt(stop)}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
