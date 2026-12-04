import os
import sqlite3

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")

def connect():
    return sqlite3.connect(DATABASE_URL.removeprefix("sqlite:///"))

def count_users() -> int:
    with connect() as con:
        return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]

def top_product() -> str:
    with connect() as con:
        return con.execute("SELECT name FROM products ORDER BY price DESC LIMIT 1").fetchone()[0]
