from dateutil import parser
from tabulate import tabulate

def monthly_report(rows):
    parsed = [(parser.parse(d).strftime("%b %Y"), amount) for d, amount in rows]
    return tabulate(parsed, headers=["month", "amount"])

if __name__ == "__main__":
    print(monthly_report([("2026-01-03", 120), ("2026-02-11", 80)]))
