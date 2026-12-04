from tabulate import tabulate

def render(items):
    return tabulate([(k, v) for k, v in items.items()], headers=["item", "qty"])
