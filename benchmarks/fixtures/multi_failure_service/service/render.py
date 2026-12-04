import yaml
from tabulate import tabulate
from .repo import list_orders

def orders_table() -> str:
    return tabulate(list_orders(), headers=["id", "item", "qty"])

def orders_yaml() -> str:
    return yaml.safe_dump([{"id": i, "item": it, "qty": q} for i, it, q in list_orders()])
