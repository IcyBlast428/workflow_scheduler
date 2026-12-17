"""按结算日核算支付批次。"""
from datetime import datetime
import json
from pathlib import Path


def settlement_days(batches):
    days = set()
    for batch in batches:
        day = datetime.strptime(batch["settled_at"], "%Y-%m-%d")
        days.add(day.date())
    return sorted(days)


if __name__ == "__main__":
    data = json.loads(Path(__file__).with_name("batches.json").read_text(encoding="utf-8"))
    print("结算批次数", len(data), flush=True)
    print("结算日", settlement_days(data))
