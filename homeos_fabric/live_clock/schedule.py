"""家と司令塔を30分ごとに起動し直す予定（Fabric の予定実行）。本人の許可は 2026-12-15。

  python live_clock/schedule.py add "2026-12-20 00:05" "2026-12-27 23:59"    # 日本時間。終わりは必ず要る
  python live_clock/schedule.py list
  python live_clock/schedule.py remove                                       # 2つとも外す

許可の範囲を、道具の中で守る: 対象は下の2つだけ／試用の容量のときだけ／終わりは 12/27 まで。
すでに動いていれば、あとから来た方は何もせずに終わる（homeos_live/turn.py）。
"""
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fabric_items as fi  # noqa: E402

TARGETS = ("nb_homeos_home", "nb_homeos_live")
LAST = dt.datetime(2026, 12, 27, 23, 59)
EVERY_MIN = 30


def path(name):
    return f"/workspaces/{fi.ft.workspace_id()}/items/{fi.find('Notebook', name)}/jobs/RunNotebook/schedules"


def listed(name):
    return fi.ft.api("GET", path(name)).json().get("value", [])


def check(a: dt.datetime, b: dt.datetime):
    if not a < b <= LAST:
        raise SystemExit("終わりは、始まりより後で、2026-12-27 23:59 まで")


def add(a, b):
    check(a, b)
    print("容量:", fi.trial_only())
    for n in TARGETS:
        if listed(n):
            raise SystemExit(f"{n} にはもう予定がある。先に remove")
    for n in TARGETS:
        conf = {"type": "Cron", "interval": EVERY_MIN, "startDateTime": a.isoformat(), "endDateTime": b.isoformat(), "localTimeZoneId": "Tokyo Standard Time"}
        fi.ft.api("POST", path(n), json={"enabled": True, "configuration": conf})
        print("入れた:", n, a, "～", b)


def remove():
    for n in TARGETS:
        for s in listed(n):
            fi.ft.api("DELETE", f"{path(n)}/{s['id']}")
            print("外した:", n)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "add":
        add(*(dt.datetime.fromisoformat(x) for x in sys.argv[2:4]))
    elif sys.argv[1] == "remove":
        remove()
    for n in TARGETS:
        print(n, json.dumps([{k: s[k] for k in ("enabled", "configuration")} for s in listed(n)], ensure_ascii=False) or "予定なし")
