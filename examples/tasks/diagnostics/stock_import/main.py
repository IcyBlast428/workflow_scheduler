"""按仓库汇总到货件数。"""
import csv
from pathlib import Path


def load_stock():
    source = Path(__file__).with_name("stock.csv")
    print(f"正在读取库存快照 {source.name}", flush=True)
    with source.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


if __name__ == "__main__":
    rows = load_stock()
    print("总库存", sum(int(row["qty"]) for row in rows))
