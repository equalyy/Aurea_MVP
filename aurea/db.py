# Подключение к SQLite, создание схемы и управление транзакциями.
# Этот модуль используют обработчики Flask, расчёт расписания и импорт данных.

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from flask import current_app, g


# Подключение хранится в контексте Flask. Строки можно читать по именам столбцов, а внешние ключи учитываются при записи.
def get_db():
    if "db" not in g:
        connection = sqlite3.connect(current_app.config["DATABASE"], isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        g.db = connection
    return g.db


# Flask вызывает этот обработчик по завершении контекста, в том числе после ошибки.
def close_db(error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


# Создаём каталог и таблицы при первом запуске и подготавливаем старые базы для экспорта.
def init_db():
    database = Path(current_app.config["DATABASE"])
    database.parent.mkdir(parents=True, exist_ok=True)
    schema = Path(__file__).with_name("schema.sql")
    db = get_db()
    db.executescript(schema.read_text(encoding="utf-8"))
    # Подписки из старых версий получают постоянные ключи для переноса между базами.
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


# BEGIN IMMEDIATE заранее получает блокировку записи SQLite.
# Группа изменений сохраняется целиком при успехе и откатывается при исключении.
@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
