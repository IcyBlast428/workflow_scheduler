"""生成各渠道下单转化率。"""
import json
from pathlib import Path


def report(rows):
    for channel in rows:
        visits = channel["visits"]
        orders = channel["orders"]
        print(channel["name"], "访问量", visits, "订单量", orders, flush=True)
        conversion = orders / visits
        print(f"下单转化率 {conversion:.1%}", flush=True)


if __name__ == "__main__":
    report(json.loads(Path(__file__).with_name("channels.json").read_text(encoding="utf-8")))
