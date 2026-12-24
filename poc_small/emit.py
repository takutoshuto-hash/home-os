"""仮想の家のイベントを送り出す（Fabric の Eventstream に流す前の形）。

  python emit.py --seed 29 --out events_seed29.jsonl            # 1日分を一気にファイルへ
  python emit.py --seed 29 --live                                # 本当の時間で流す（仮想の1日＝1時間）
  python emit.py --seed 29 --live --speed 1440                   # 確認用に速く流す（仮想の1日＝1分）
  python emit.py --history 30 --out history_30days.jsonl         # 過去30日分（Lakehouse に入れる履歴）

--live のとき、承認された行動は actions.jsonl（1行1件の JSON）から読む。
--fabric を付けると、Fabric の Eventstream（カスタムエンドポイント・Event Hubs 互換）へ送る。
  python emit.py --seed 29 --fabric                              # 1日分を一気に Fabric へ
  python emit.py --seed 29 --live --speed 1440 --fabric          # 仮想の1日＝1分で Fabric へ流す
接続先は fabric_local.json（git に入れない）。認証は Microsoft のサインイン（Entra ID）で、
キーは使わない。初回はブラウザが開くので、組織のユーザーでサインインする。
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
from homeos_small import model as M  # noqa: E402
from homeos_small.sim import Day, Plan, VirtualHome  # noqa: E402


RUN_ID = ""


def send(ev: dict, out):
    ev = dict(ev, run_id=RUN_ID, ingested_at=datetime.now(timezone.utc).isoformat())
    out.write(json.dumps(ev, ensure_ascii=False) + "\n")


class FabricOut:
    """Eventstream のカスタムエンドポイントへ送る。write() でためて、flush() でまとめて送る。"""

    def __init__(self, conf_path: Path):
        from azure.eventhub import EventData, EventHubProducerClient
        from fabric_auth import credential
        conf = json.loads(conf_path.read_text(encoding="utf-8"))
        cred = credential()
        self._EventData = EventData
        self._client = EventHubProducerClient(
            fully_qualified_namespace=conf["eventhub_namespace"],
            eventhub_name=conf["eventhub_name"], credential=cred)
        self._buf: list[str] = []
        self.sent = 0

    def write(self, line: str):
        self._buf.append(line.rstrip("\n"))

    def flush(self):
        while self._buf:
            batch = self._client.create_batch()
            n = 0
            for line in self._buf:
                try:
                    batch.add(self._EventData(line))
                except ValueError:      # 1回の送信に入りきらない分は次へ
                    break
                n += 1
            self._client.send_batch(batch)
            self.sent += n
            self._buf = self._buf[n:]

    def close(self):
        self.flush()
        self._client.close()


def read_actions(path: Path, done: int, vh: VirtualHome) -> int:
    if not path.exists():
        return done
    lines = path.read_text(encoding="utf-8").splitlines()
    for line in lines[done:]:
        a = json.loads(line)
        vh.apply(Plan(a.get("wash_start"), a.get("method", "outdoor"), a.get("dryer_start"),
                      a.get("take_in_now", False), a.get("take_in_at")))
    return len(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--history", type=int, help="過去 N 日分をまとめて出す（日付は seed の順）")
    ap.add_argument("--out", help="出力ファイル（省略すると画面）")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--speed", type=float, default=M.SPEED, help="仮想の時間 ÷ 本当の時間")
    ap.add_argument("--actions", default="actions.jsonl")
    ap.add_argument("--fabric", action="store_true", help="Fabric の Eventstream へ送る")
    ap.add_argument("--conf", default=str(Path(__file__).with_name("fabric_local.json")))
    ap.add_argument("--run-id", help="この実行の名前（省略すると seed と時刻から作る）")
    a = ap.parse_args()
    global RUN_ID
    RUN_ID = a.run_id or f"s{a.seed}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    if a.fabric:
        out = FabricOut(Path(a.conf))
    else:
        out = open(a.out, "w", encoding="utf-8") if a.out else sys.stdout
    try:
        run(a, out)
    finally:
        if a.fabric:
            out.close()
            print(f"Fabric へ {out.sent} 件送りました（run_id={RUN_ID}）", file=sys.stderr)
        else:
            out.flush()


def run(a, out):

    if a.history:
        for i in range(a.history):
            vh = VirtualHome(day=Day.generate(a.seed + i))
            vh.plan = Plan(10 * 60, "outdoor")      # 履歴は「今までどおり」の暮らし
            vh.run_until(M.DAY_MIN)
            for ev in vh.events:
                send(dict(ev, sim_day=i), out)
            out.flush()
        return

    vh = VirtualHome(day=Day.generate(a.seed), alert=True)
    cursor, done = 0, 0
    step_sec = M.STEP_MIN * 60 / a.speed
    t_next = time.monotonic()
    while vh.minute < M.DAY_MIN:
        if a.live:
            done = read_actions(Path(a.actions), done, vh)
        vh.step()
        for ev in vh.events[cursor:]:
            send(ev, out)
        cursor = len(vh.events)
        out.flush()
        if a.live:
            t_next += step_sec
            time.sleep(max(0.0, t_next - time.monotonic()))


if __name__ == "__main__":
    main()
