import calendar
import re
from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from .db import transaction

MOSCOW = ZoneInfo("Europe/Moscow")
MONTH_NAMES = (
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
)
MONTH_GENITIVE = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
MONTH_SHORT = (
    "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
)
WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def moscow_today():
    return datetime.now(MOSCOW).date()


def parse_date(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Укажите существующую дату.") from error


def parse_money(value):
    if not re.fullmatch(r"[0-9]{1,9}(?:[.,][0-9]{1,2})?", value):
        raise ValueError("Введите сумму в рублях, до 9 цифр и 2 знаков после запятой.")
    rubles, _, pennies = value.replace(",", ".").partition(".")
    cents = int(rubles) * 100 + int(pennies.ljust(2, "0"))
    if cents == 0:
        raise ValueError("Сумма должна быть больше нуля.")
    return cents


def money(cents):
    rubles, pennies = divmod(cents, 100)
    return f"{rubles:,}".replace(",", "\u202f") + f",{pennies:02d}\u00a0₽"


def date_label(value, with_year=False):
    value = date.fromisoformat(value) if isinstance(value, str) else value
    label = f"{value.day} {MONTH_GENITIVE[value.month - 1]}"
    return f"{label} {value.year}" if with_year else label


def month_label(value):
    return f"{MONTH_NAMES[value.month - 1].capitalize()} {value.year}"


def month_index(value):
    return (value.year - 1) * 12 + value.month - 1


def anchored_date(index, day):
    year, month = divmod(index, 12)
    year += 1
    month += 1
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def shift_months(value, offset):
    index = month_index(value) + offset
    if index < 0:
        return date.min
    if index > month_index(date.max):
        return date.max
    return anchored_date(index, value.day)


def add_days(value, offset):
    ordinal = max(date.min.toordinal(), min(date.max.toordinal(), value.toordinal() + offset))
    return date.fromordinal(ordinal)


def month_end(value):
    return anchored_date(month_index(value), 31)


def plan_dates(first, period, through, since=date.min):
    step = 12 if period == "year" else 1
    anchor = month_index(first)
    first_index = anchor + max(0, (month_index(since) - anchor) // step) * step
    for index in range(first_index, month_index(through) + 1, step):
        scheduled = anchored_date(index, first.day)
        if since <= scheduled <= through:
            yield scheduled


def normalized_cost(subscriptions):
    monthly = yearly = 0
    for subscription in subscriptions:
        if subscription["period"] == "month":
            monthly += subscription["amount_cents"]
        else:
            yearly += subscription["amount_cents"]
    # Divide the full yearly total, then round once to the nearest kopeck.
    quotient, remainder = divmod(yearly, 12)
    return monthly + quotient + int(remainder >= 6)


def generate_schedule(db, subscription, through):
    previous = subscription["generated_through"]
    if previous and previous >= through.isoformat():
        return
    since = add_days(date.fromisoformat(previous), 1) if previous else date.min
    dates = plan_dates(
        date.fromisoformat(subscription["first_charge_on"]), subscription["period"], through, since
    )
    db.executemany(
        """
        INSERT INTO payments (subscription_id, scheduled_on, amount_cents)
        VALUES (?, ?, ?)
        ON CONFLICT (subscription_id, scheduled_on) DO NOTHING
        """,
        (
            (subscription["id"], scheduled.isoformat(), subscription["amount_cents"])
            for scheduled in dates
        ),
    )
    db.execute(
        "UPDATE subscriptions SET generated_through = ? WHERE id = ?",
        (through.isoformat(), subscription["id"]),
    )


def refresh_schedule(db, today):
    horizon = shift_months(today, 12)
    candidates = """
        SELECT * FROM subscriptions
        WHERE active = 1 AND (generated_through IS NULL OR generated_through < ?)
    """
    params = (horizon.isoformat(),)
    if db.execute(candidates, params).fetchone() is None:
        return
    with transaction(db):
        for subscription in db.execute(candidates, params).fetchall():
            generate_schedule(db, subscription, horizon)


def store_subscription(db, details, transfer_key=None):
    result = db.execute(
        """
        INSERT INTO subscriptions (
            name, category, amount_cents, period, first_charge_on, active, is_demo, generated_through
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            details["name"], details["category"], details["amount_cents"], details["period"],
            details["first_charge_on"], details["active"], details.get("is_demo", False),
            details.get("generated_through"),
        ),
    )
    db.execute(
        "INSERT INTO subscription_keys (subscription_id, transfer_key) VALUES (?, ?)",
        (result.lastrowid, transfer_key or uuid4().hex),
    )
    return result.lastrowid


def insert_subscription(db, details, today, is_demo=False):
    identifier = store_subscription(db, {**details, "is_demo": is_demo})
    if details["active"]:
        subscription = db.execute(
            "SELECT * FROM subscriptions WHERE id = ?", (identifier,)
        ).fetchone()
        generate_schedule(db, subscription, shift_months(today, 12))
    return identifier


def edit_subscription(db, identifier, details, today):
    changed = db.execute(
        "UPDATE subscriptions SET name = ?, category = ?, amount_cents = ? WHERE id = ?",
        (details["name"], details["category"], details["amount_cents"], identifier),
    )
    if changed.rowcount != 1:
        return False
    db.execute(
        """
        UPDATE payments SET amount_cents = ?
        WHERE subscription_id = ? AND status = 'pending' AND scheduled_on > ?
        """,
        (details["amount_cents"], identifier, today.isoformat()),
    )
    return True


def set_activity(db, subscription, active, today):
    if bool(subscription["active"]) == active:
        return
    identifier = subscription["id"]
    if active:
        previous_day = (today - timedelta(days=1)).isoformat() if today > date.min else None
        db.execute(
            "UPDATE subscriptions SET active = 1, generated_through = ? WHERE id = ?",
            (previous_day, identifier),
        )
        resumed = db.execute("SELECT * FROM subscriptions WHERE id = ?", (identifier,)).fetchone()
        generate_schedule(db, resumed, shift_months(today, 12))
    else:
        db.execute("UPDATE subscriptions SET active = 0 WHERE id = ?", (identifier,))
        db.execute(
            "DELETE FROM payments WHERE subscription_id = ? AND status = 'pending' AND scheduled_on > ?",
            (identifier, today.isoformat()),
        )


def settle_payment(db, identifier, status, paid_on=None):
    result = db.execute(
        "UPDATE payments SET status = ?, paid_on = ? WHERE id = ? AND status = 'pending'",
        (status, paid_on.isoformat() if paid_on else None, identifier),
    )
    return result.rowcount == 1
