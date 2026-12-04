import sqlite3
from . import settings

def _con():
    return sqlite3.connect(settings.DATABASE_URL.removeprefix("sqlite:///"))

def list_orders():
    with _con() as con:
        return con.execute("SELECT id, item, qty FROM orders ORDER BY id").fetchall()
