import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from flask import current_app, g


def get_db():
    if "db" not in g:
        connection = sqlite3.connect(current_app.config["DATABASE"], isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        g.db = connection
    return g.db


def close_db(error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db():
    database = Path(current_app.config["DATABASE"])
    database.parent.mkdir(parents=True, exist_ok=True)
    schema = Path(__file__).with_name("schema.sql")
    db = get_db()
    db.executescript(schema.read_text(encoding="utf-8"))
    missing_keys = """
        SELECT s.id FROM subscriptions AS s
        WHERE NOT EXISTS (SELECT 1 FROM subscription_keys AS k WHERE k.subscription_id = s.id)
    """
    if db.execute(missing_keys).fetchone() is not None:
        with transaction(db):
            db.executemany(
                "INSERT INTO subscription_keys (subscription_id, transfer_key) VALUES (?, ?)",
                ((row["id"], uuid4().hex) for row in db.execute(missing_keys).fetchall()),
            )


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
