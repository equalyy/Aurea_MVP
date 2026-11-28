# Команда Flask seed-demo наполняет локальную базу учебными подписками.
# Даты рассчитываются от дня запуска, чтобы данные подходили для просмотра календаря и графиков.

from datetime import date

import click
from flask import current_app
from flask.cli import with_appcontext

from .db import get_db, transaction
from .domain import add_days, insert_subscription, set_activity, settle_payment, shift_months

# Для записи задаются название, категория, цена в копейках, период и смещение даты от текущего дня.
DATA = (
    ("Люмен Видео", "Видео и кино", 749_00, "month", 2),
    ("Пульс Аудио", "Музыка", 399_00, "month", 5),
    ("Нова Диск", "Облачные сервисы", 299_00, "month", 8),
    ("Линия Студия", "Дизайн", 1290_00, "month", -2),
    ("Слово Плюс", "Образование", 690_00, "month", -12),
    ("Модуль Про", "Продуктивность", 5400_00, "year", -61),
    ("Орбита Архив", "Облачные сервисы", 2400_00, "year", 12),
    ("Кадр Плюс", "Видео и кино", 449_00, "month", -16),
)


# Маркер в app_state позволяет запустить команду несколько раз без повторной загрузки.
@click.command("seed-demo")
@with_appcontext
def seed_demo():
    """Добавить вымышленные подписки и историю оплат."""
    db = get_db()
    today = current_app.config["TODAY"]()
    history_start = shift_months(today, -3)
    with transaction(db):
        if db.execute("SELECT 1 FROM app_state WHERE key = ?", ("demo_seed_v1",)).fetchone():
            click.echo("Учебный набор уже был добавлен.")
            return

        # У месячных подписок начало подбирается так, чтобы показать несколько месяцев истории.
        for name, category, amount, period, offset in DATA:
            first = add_days(today, offset)
            if period == "month":
                candidate = shift_months(first, -3)
                first = candidate if candidate >= history_start else shift_months(first, -2)
            identifier = insert_subscription(
                db,
                {
                    "name": name, "category": category, "amount_cents": amount,
                    "period": period, "first_charge_on": first.isoformat(), "active": True,
                },
                today,
                is_demo=True,
            )
            past = db.execute(
                """
                SELECT id, scheduled_on FROM payments
                WHERE subscription_id = ? AND scheduled_on < ?
                ORDER BY scheduled_on
                """,
                (identifier, today.isoformat()),
            ).fetchall()
            # Из прошлых списаний формируем пример оплат, одной просрочки и одного пропуска.
            for index, payment in enumerate(past):
                if name == "Линия Студия" and index == len(past) - 1:
                    continue
                if name == "Слово Плюс" and index == len(past) - 2:
                    settle_payment(db, payment["id"], "skipped")
                    continue
                settled_on = date.fromisoformat(payment["scheduled_on"])
                settle_payment(db, payment["id"], "paid", settled_on)

            # Одну из учебных подписок ставим на паузу, чтобы её можно было увидеть в соответствующем фильтре.
            if name == "Кадр Плюс":
                subscription = db.execute("SELECT * FROM subscriptions WHERE id = ?", (identifier,)).fetchone()
                set_activity(db, subscription, False, today)

        db.execute("INSERT INTO app_state (key) VALUES (?)", ("demo_seed_v1",))
    click.echo("Добавлено 8 учебных подписок с вымышленной историей оплат.")
