"""生成当日订单金额汇总。"""
import csv
from pathlib import Path
from totals import order_total


if __name__ == "__main__":
    with Path(__file__).with_name("orders.csv").open(encoding="utf-8", newline="") as stream:
        orders = csv.DictReader(stream)
        print("订单列", orders.fieldnames, flush=True)
        print("订单总额", order_total(orders))
