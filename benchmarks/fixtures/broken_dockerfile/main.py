from tabulate import tabulate

def table():
    return tabulate([["ok", 1]], headers=["status", "code"])

if __name__ == "__main__":
    print(table())
