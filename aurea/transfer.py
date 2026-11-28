# Чтение, проверка, запись и перенос данных в CSV и JSON.
# Логика работает со стабильными ключами подписок и сохраняет весь импорт одной транзакцией.

import csv
import io
import json
import re
from dataclasses import dataclass
from decimal import Decimal

from .db import transaction
from .domain import generate_schedule, parse_date, parse_money, plan_dates, shift_months, store_subscription

# Форматы используют общий лимит файла, фиксированную версию JSON и набор разрешённых полей.
UPLOAD_LIMIT = 16 * 1024 * 1024
VERSION = 1
ACTIVITY_FILTERS = {"all": "Все подписки", "active": "Активные подписки", "paused": "Подписки на паузе"}
CSV_FIELDS = (
    "type", "key", "name", "category", "amount", "period", "first_charge_on", "active", "is_demo",
    "generated_through", "scheduled_on", "paid_on", "status",
)
SUBSCRIPTION_FIELDS = ("name", "category", "amount_cents", "period", "first_charge_on", "active", "is_demo")
PAYMENT_FIELDS = ("amount_cents", "paid_on", "status")
FORMULA_PREFIXES = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


# Обработчик страницы получает список сообщений, который можно показать рядом с формой.
class ImportFailure(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__(issues[0])


# После проверки храним данные отдельно от их номера строки или позиции в JSON.
@dataclass(frozen=True)
class Record:
    location: str
    key: str
    details: dict


# Определяем текст, который табличный редактор может принять за формулу, и префикс, который нужно сохранить при переносе.
def formula_risk(value):
    return value.startswith(("'", "\t", "\r", "\n")) or value.lstrip().startswith(FORMULA_PREFIXES)


# Добавляем защитный апостроф к потенциальной формуле или к исходному апострофу.
def escape_csv_text(value):
    return "'" + value if formula_risk(value) else value


# При импорте снимаем только предусмотренный форматом защитный префикс.
def unescape_csv_text(value):
    return value[1:] if value.startswith("'") and formula_risk(value[1:]) else value


# В файлах суммы записываются в рублях с точкой и двумя знаками, удобными для обратного разбора.
def amount_string(cents):
    rubles, pennies = divmod(cents, 100)
    return f"{rubles}.{pennies:02d}"


# Собираем выбранные подписки и всю их историю. Платёж ссылается на стабильный ключ вместо внутреннего ID.
def export_records(db, activity):
    rows = db.execute(
        """
        SELECT k.transfer_key, s.name, s.category, s.amount_cents, s.period, s.first_charge_on,
               s.active, s.is_demo, s.generated_through,
               p.scheduled_on, p.amount_cents AS payment_amount, p.paid_on, p.status
        FROM subscriptions AS s
        JOIN subscription_keys AS k ON k.subscription_id = s.id
        LEFT JOIN payments AS p ON p.subscription_id = s.id
        WHERE (? = 'all' OR s.active = ?)
        ORDER BY s.id, p.scheduled_on
        """,
        (activity, int(activity == "active")),
    )
    subscriptions = {}
    payments = []
    for row in rows:
        key = row["transfer_key"]
        if key not in subscriptions:
            subscriptions[key] = {
                "key": key, "name": row["name"], "category": row["category"],
                "amount": amount_string(row["amount_cents"]), "period": row["period"],
                "first_charge_on": row["first_charge_on"], "active": bool(row["active"]),
                "is_demo": bool(row["is_demo"]), "generated_through": row["generated_through"],
            }
        if row["scheduled_on"] is not None:
            payments.append({
                "key": key, "scheduled_on": row["scheduled_on"], "paid_on": row["paid_on"],
                "status": row["status"], "amount": amount_string(row["payment_amount"]),
            })
    return {"version": VERSION, "subscriptions": list(subscriptions.values()), "payments": payments}


# JSON хранит два массива, а CSV хранит оба типа записей в одной таблице с BOM для UTF-8.
def encode_records(records, file_format):
    if file_format == "json":
        return (json.dumps(records, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer, fieldnames=CSV_FIELDS, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\n",
    )
    writer.writeheader()
    for subscription in records["subscriptions"]:
        writer.writerow({
            **subscription, "type": "subscription",
            "name": escape_csv_text(subscription["name"]),
            "category": escape_csv_text(subscription["category"]),
            "active": int(subscription["active"]), "is_demo": int(subscription["is_demo"]),
        })
    for payment in records["payments"]:
        writer.writerow({"type": "payment", **payment})
    return buffer.getvalue().encode("utf-8-sig")


# Проверяем заголовки и ширину строк. Запоминаем номер, чтобы точно указать место ошибки.
def csv_rows(content):
    first_line = content.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(content, newline=""), delimiter=";" if ";" in first_line else ",", strict=True)
    location = "Строка 1"
    try:
        headers = next(reader, [])
        if len(headers) != len(set(headers)) or not {"type", "key"}.issubset(headers):
            raise ImportFailure(["Строка 1. Укажите уникальные заголовки, включая type и key."])
        unknown = sorted(set(headers) - set(CSV_FIELDS))
        if unknown:
            raise ImportFailure([f"Строка 1. Неизвестные заголовки: {', '.join(unknown)}."])
        while True:
            location = f"Строка {reader.line_num + 1}"
            values = next(reader, None)
            if values is None:
                break
            if not values or all(not item.strip() for item in values):
                continue
            if len(values) != len(headers):
                raise ImportFailure([f"{location}. Количество ячеек отличается от числа заголовков."])
            row = dict(zip(headers, values, strict=True))
            for field in ("name", "category"):
                if field in row:
                    row[field] = unescape_csv_text(row[field])
            yield location, row["type"], row
    except csv.Error as error:
        raise ImportFailure([f"{location}. Проверьте разделители, кавычки и длину строки CSV."]) from error


# Проверяем версию и структуру документа. Decimal сохраняет десятичную точность чисел при чтении.
def json_rows(content):
    try:
        data = json.loads(content, parse_float=Decimal)
    except json.JSONDecodeError as error:
        raise ImportFailure([f"Строка {error.lineno}, столбец {error.colno}. Проверьте синтаксис JSON."]) from error
    except (ValueError, RecursionError) as error:
        raise ImportFailure(["Проверьте структуру и числовые значения JSON."]) from error
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != VERSION:
        raise ImportFailure(["Файл JSON должен содержать объект с полем version, равным 1."])
    for key, kind, label in (
        ("subscriptions", "subscription", "Подписка"),
        ("payments", "payment", "Платёж"),
    ):
        records = data.get(key, [] if kind == "payment" else None)
        if not isinstance(records, list):
            raise ImportFailure([f"Поле {key} должно содержать массив записей."])
        for index, row in enumerate(records, 1):
            yield f"{label} №{index}", kind, row


# Обязательный текст очищается от внешних пробелов и проверяется по допустимой длине.
def text_field(value, label, maximum):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Укажите {label}.")
    if len(value.strip()) > maximum or "\x00" in value:
        raise ValueError(f"Проверьте поле «{label}», допустимо до {maximum} символов.")
    return value.strip()


# Приводим допустимые флаги CSV и JSON к одному логическому значению.
def bool_field(value, name):
    if isinstance(value, str):
        value = value.casefold()
    if value in (True, 1, "1", "true"):
        return True
    if value in (False, 0, "0", "false"):
        return False
    raise ValueError(f"В поле {name} укажите 1 или 0, true или false.")


# Проверяем ISO-дату и указываем в сообщении, к какому полю относится ошибка.
def iso_field(value, label, optional=False):
    if optional and value in (None, ""):
        return None
    try:
        return parse_date(str(value)).isoformat()
    except ValueError as error:
        raise ValueError(f"{label}. {error}") from error


# Приводим поля подписки из файла к тому представлению, которое принимает база.
def subscription_fields(row):
    period = row.get("period")
    if period not in ("month", "year"):
        raise ValueError("Период должен быть month (месяц) или year (год).")
    demo = row.get("is_demo")
    return {
        "name": text_field(row.get("name"), "название", 80),
        "category": text_field(row.get("category"), "категорию", 50),
        "amount_cents": parse_money(str(row.get("amount", ""))),
        "period": period,
        "first_charge_on": iso_field(row.get("first_charge_on"), "Первое списание"),
        "active": bool_field(row.get("active"), "active"),
        "is_demo": bool_field(demo, "is_demo") if demo not in (None, "") else False,
        "generated_through": iso_field(row.get("generated_through"), "Граница графика", optional=True),
    }


# Проверяем статус и требуем фактическую дату только для оплаты. Она должна быть не позже сегодня.
def payment_fields(row, today):
    status = row.get("status")
    if status not in ("pending", "paid", "skipped"):
        raise ValueError("Статус должен быть pending, paid или skipped.")
    paid_on = iso_field(row.get("paid_on"), "Фактическая дата", optional=status != "paid")
    if paid_on and (status != "paid" or paid_on > today.isoformat()):
        raise ValueError("Фактическую дату указывают только для оплаты, сегодня или раньше.")
    return {
        "scheduled_on": iso_field(row.get("scheduled_on"), "Плановая дата"),
        "paid_on": paid_on,
        "status": status,
        "amount_cents": parse_money(str(row.get("amount", ""))),
    }


# Читаем оба формата через общее представление. Повторы и ошибки в самом файле выявляются до записи в SQLite.
def decode_records(content, file_format, today):
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ImportFailure(["Сохраните файл в кодировке UTF-8 и повторите импорт."]) from error

    rows = json_rows(decoded) if file_format == "json" else csv_rows(decoded)
    subscriptions = {}
    payments = {}
    issues = []
    for location, kind, row in rows:
        try:
            if not isinstance(row, dict):
                raise ValueError("Запись должна быть объектом.")
            key = row.get("key")
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key):
                raise ValueError("Ключ key должен содержать 1–64 латинские буквы, цифры, дефисы или подчёркивания.")
            if kind == "subscription":
                if key in subscriptions:
                    raise ValueError("В файле уже есть подписка с этим ключом.")
                subscriptions[key] = Record(location, key, subscription_fields(row))
            elif kind == "payment":
                fields = payment_fields(row, today)
                payment_key = (key, fields["scheduled_on"])
                if payment_key in payments:
                    raise ValueError("В файле уже есть платёж этой подписки на указанную дату.")
                payments[payment_key] = Record(location, key, fields)
            else:
                raise ValueError("В поле type укажите subscription или payment.")
        except ValueError as error:
            issues.append(f"{location}. {error}")
    if issues:
        raise ImportFailure(issues)
    if not subscriptions and not payments:
        raise ImportFailure(["В файле нет записей для импорта."])
    return subscriptions, payments.values()


# Плановая дата должна соответствовать периодичности подписки. У подписки на паузе нет будущих ожидаемых платежей.
def check_payment(payment, subscription, today):
    scheduled = parse_date(payment.details["scheduled_on"])
    first = parse_date(subscription["first_charge_on"])
    if next(plan_dates(first, subscription["period"], scheduled, since=scheduled), None) is None:
        raise ImportFailure([f"{payment.location}. Плановая дата не совпадает с графиком подписки."])
    if not subscription["active"] and payment.details["status"] == "pending" and scheduled > today:
        raise ImportFailure([f"{payment.location}. У подписки на паузе не может быть будущего ожидаемого платежа."])


# Сначала сопоставляем подписки, затем добавляем их платежи и достраиваем расписание.
# Совпадающие записи пропускаются. При конфликте транзакция откатывает всё, что успело добавиться.
def import_records(db, subscriptions, payments, today):
    created_subscriptions = created_payments = 0
    inserted = []
    resolved = {}
    with transaction(db):
        existing = {
            row["transfer_key"]: row
            for row in db.execute(
                """
                SELECT s.*, k.transfer_key FROM subscriptions AS s
                JOIN subscription_keys AS k ON k.subscription_id = s.id
                """
            )
        }
        for key, record in subscriptions.items():
            details = record.details
            found = existing.get(key)
            if found is None:
                identifier = store_subscription(db, details, transfer_key=key)
                added = {**details, "id": identifier}
                resolved[key] = added
                inserted.append(added)
                created_subscriptions += 1
            else:
                if any(found[field] != details[field] for field in SUBSCRIPTION_FIELDS):
                    raise ImportFailure([f"{record.location}. Подписка с этим ключом уже есть и отличается от файла."])
                resolved[key] = found

        # Платёж может ссылаться на подписку из текущего файла или уже существующую в базе.
        for record in payments:
            subscription = resolved.get(record.key) or existing.get(record.key)
            if subscription is None:
                raise ImportFailure([f"{record.location}. Подписка с таким ключом не найдена."])
            check_payment(record, subscription, today)
            details = record.details
            params = (subscription["id"], details["scheduled_on"])
            found = db.execute(
                "SELECT amount_cents, paid_on, status FROM payments WHERE subscription_id = ? AND scheduled_on = ?",
                params,
            ).fetchone()
            if found is not None:
                if any(found[field] != details[field] for field in PAYMENT_FIELDS):
                    raise ImportFailure([f"{record.location}. Платёж на эту дату уже есть и отличается от файла."])
                continue
            db.execute(
                "INSERT INTO payments (subscription_id, scheduled_on, amount_cents, paid_on, status) VALUES (?, ?, ?, ?, ?)",
                (*params, *(details[field] for field in PAYMENT_FIELDS)),
            )
            created_payments += 1

        # Сначала записываем импортированную историю, чтобы генератор заполнил лишь отсутствующие даты графика.
        horizon = shift_months(today, 12)
        for subscription in inserted:
            if subscription["active"]:
                generate_schedule(db, subscription, horizon)
    return created_subscriptions, created_payments
