from decimal import Decimal


def order_total(orders):
    total = Decimal(0)
    for order in orders:
        total += Decimal(order["amount"])
    return total
