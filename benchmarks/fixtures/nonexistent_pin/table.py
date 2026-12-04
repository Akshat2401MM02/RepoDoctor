from tabulate import tabulate

def grid(rows):
    return tabulate(rows, tablefmt="github")
