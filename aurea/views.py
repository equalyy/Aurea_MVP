import re
from datetime import date
from itertools import groupby

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .db import get_db, transaction
from .domain import (
    MONTH_GENITIVE,
    MONTH_SHORT,
    WEEKDAYS,
    add_days,
    edit_subscription,
    insert_subscription,
    month_end,
    month_label,
    normalized_cost,
    parse_date,
    parse_money,
    refresh_schedule,
    set_activity,
    settle_payment,
    shift_months,
)

bp = Blueprint("tracker", __name__)

PAYMENT_SELECT = """
    SELECT p.*, s.name, s.category, s.is_demo
    FROM payments AS p JOIN subscriptions AS s ON s.id = p.subscription_id
"""
STATUS_LABELS = {"pending": "Ожидается", "paid": "Оплачен", "skipped": "Пропущен"}
CATEGORIES = {
    "Видео и кино": ("film-strip", "plum"),
    "Музыка": ("headphones", "green"),
    "Облачные сервисы": ("cloud", "blue"),
    "Дизайн": ("pen-nib", "amber"),
    "Образование": ("book-open", "blue"),
    "Продуктивность": ("squares-four", "plum"),
}


@bp.before_request
def open_tracker():
    g.today = current_app.config["TODAY"]()
    if request.method == "GET":
        refresh_schedule(get_db(), g.today)


@bp.app_context_processor
def common_context():
    today = g.get("today") or current_app.config["TODAY"]()
    db = get_db()
    overdue = db.execute(
        "SELECT COUNT(*) FROM payments WHERE status = 'pending' AND scheduled_on < ?",
        (today.isoformat(),),
    ).fetchone()[0]
    soon = db.execute(
        "SELECT COUNT(*) FROM payments WHERE status = 'pending' AND scheduled_on BETWEEN ? AND ?",
        (today.isoformat(), add_days(today, 7).isoformat()),
    ).fetchone()[0]
    demo_present = db.execute("SELECT 1 FROM subscriptions WHERE is_demo = 1 LIMIT 1").fetchone()
    return {
        "today": today,
        "date_heading": f"{WEEKDAYS[today.weekday()].capitalize()}, {today.day} "
                        f"{MONTH_GENITIVE[today.month - 1]} {today.year}",
        "status_labels": STATUS_LABELS,
        "status_icon": {"pending": "clock", "paid": "check", "skipped": "minus"},
        "category_icons": CATEGORIES,
        "notices": {"overdue": overdue, "soon": soon},
        "demo_present": demo_present is not None,
    }


def payment_rows(condition, params, order, limit=None):
    # SQL fragments come from the view functions. All filter values are parameters.
    sql = f"{PAYMENT_SELECT} WHERE {condition} ORDER BY {order}"
    if limit is not None:
        sql += " LIMIT ?"
        params = (*params, limit)
    return get_db().execute(sql, params).fetchall()


def calendar_filters(values, today):
    view = values.get("view", "upcoming")
    if view not in ("upcoming", "overdue", "month"):
        view = "upcoming"
    status = values.get("status", "all")
    if status not in STATUS_LABELS:
        status = "all"
    return {
        "view": view,
        "month": selected_month(values.get("month"), today),
        "status": status,
    }


def selected_month(raw, today):
    if raw and re.fullmatch(r"[0-9]{4}-[0-9]{2}", raw):
        try:
            return date.fromisoformat(f"{raw}-01")
        except ValueError:
            pass
    return today.replace(day=1)


def month_value(month):
    return month.isoformat()[:7]


def month_navigation(month):
    return {
        "current": month_value(month),
        "label": month_label(month),
        "previous": month_value(shift_months(month, -1)) if month != date.min else None,
        "next": month_value(shift_months(month, 1)) if month.year < 9999 or month.month < 12 else None,
    }


def calendar_link(filters):
    return url_for(
        ".calendar",
        view=filters["view"],
        month=month_value(filters["month"]) if filters["view"] == "month" else None,
        status=filters["status"] if filters["view"] == "month" else None,
    )


def paid_summary(month):
    return get_db().execute(
        """
        SELECT COUNT(*) AS count, COALESCE(SUM(amount_cents), 0) AS amount
        FROM payments WHERE status = 'paid' AND paid_on BETWEEN ? AND ?
        """,
        (month.isoformat(), month_end(month).isoformat()),
    ).fetchone()


def expenses_chart(month, size):
    start = shift_months(month, 1 - size).replace(day=1)
    grouped = get_db().execute(
        """
        SELECT substr(paid_on, 1, 7) AS month, SUM(amount_cents) AS total
        FROM payments WHERE status = 'paid' AND paid_on BETWEEN ? AND ?
        GROUP BY substr(paid_on, 1, 7)
        """,
        (start.isoformat(), month_end(month).isoformat()),
    ).fetchall()
    totals = {row["month"]: row["total"] for row in grouped}
    peak = max(totals.values(), default=0)
    rough_step_rubles = max(1, (peak + 399) // 400)
    magnitude = 10 ** (len(str(rough_step_rubles)) - 1)
    candidates = ((multiple * magnitude + 9) // 10 for multiple in (10, 20, 25, 50, 100))
    step_rubles = next(candidate for candidate in candidates if candidate >= rough_step_rubles)
    bars = []
    cursor = start
    while cursor <= month:
        amount = totals.get(month_value(cursor), 0)
        bars.append(
            {
                "url": url_for(".expenses", month=month_value(cursor)),
                "short": MONTH_SHORT[cursor.month - 1],
                "label": month_label(cursor),
                "amount": amount,
                "height": f"{100 * amount / (step_rubles * 400):.3f}",
                "current": cursor == month,
            }
        )
        if cursor == month:
            break
        cursor = shift_months(cursor, 1)
    return {
        "bars": bars,
        "ticks": [f"{level * step_rubles:,}".replace(",", "\u202f") for level in range(4, -1, -1)],
        "has_data": peak > 0,
    }


def count_label(count, forms):
    last_two = count % 100
    last = count % 10
    if 11 <= last_two <= 14:
        word = forms[2]
    elif last == 1:
        word = forms[0]
    elif 2 <= last <= 4:
        word = forms[1]
    else:
        word = forms[2]
    return f"{count}\u00a0{word}"


@bp.get("/")
def overview():
    db = get_db()
    today = g.today
    month = today.replace(day=1)
    subscriptions = db.execute("SELECT period, amount_cents, active FROM subscriptions").fetchall()
    active = [subscription for subscription in subscriptions if subscription["active"]]
    overdue = db.execute(
        """
        SELECT COUNT(*) AS count, COALESCE(SUM(amount_cents), 0) AS amount
        FROM payments WHERE status = 'pending' AND scheduled_on < ?
        """,
        (today.isoformat(),),
    ).fetchone()
    upcoming = payment_rows(
        "p.status = 'pending' AND p.scheduled_on BETWEEN ? AND ?",
        (today.isoformat(), add_days(today, 30).isoformat()),
        "p.scheduled_on, p.id", limit=5,
    )
    return render_template(
        "overview.html", title="Обзор", section="overview", normalized=normalized_cost(active),
        active_count=len(active), total_count=len(subscriptions), overdue=overdue,
        overdue_label=count_label(overdue["count"], ("платёж", "платежа", "платежей")),
        paid=paid_summary(month), chart=expenses_chart(month, 4), upcoming=upcoming,
        month_name=MONTH_GENITIVE[today.month - 1],
    )


@bp.get("/subscriptions")
def subscriptions():
    all_rows = get_db().execute(
        "SELECT * FROM subscriptions ORDER BY active DESC, name COLLATE NOCASE, id"
    ).fetchall()
    filter_by = request.args.get("activity", "all")
    if filter_by not in ("all", "active", "paused"):
        filter_by = "all"
    active_count = sum(row["active"] for row in all_rows)
    rows = [row for row in all_rows if filter_by == "all" or bool(row["active"]) == (filter_by == "active")]
    return render_template(
        "subscriptions.html", title="Подписки", section="subscriptions", rows=rows,
        filter_by=filter_by, counts=(len(all_rows), active_count, len(all_rows) - active_count),
    )


def subscription_record(identifier):
    row = get_db().execute("SELECT * FROM subscriptions WHERE id = ?", (identifier,)).fetchone()
    if row is None:
        abort(404)
    return row


def validate_subscription(form, creating):
    values = {key: form.get(key, "").strip() for key in ("name", "category", "amount")}
    errors = {}
    for key, label, limit in (("name", "название", 80), ("category", "категорию", 50)):
        if not values[key]:
            errors[key] = f"Укажите {label}."
        elif len(values[key]) > limit:
            errors[key] = f"Максимальная длина — {limit} символов."
    try:
        values["amount_cents"] = parse_money(values["amount"])
    except ValueError as error:
        errors["amount"] = str(error)

    if creating:
        values["period"] = form.get("period", "")
        values["first_charge_on"] = form.get("first_charge_on", "")
        values["active"] = form.get("active") == "1"
        if values["period"] not in ("month", "year"):
            errors["period"] = "Выберите период: месяц или год."
        try:
            parse_date(values["first_charge_on"])
        except ValueError as error:
            errors["first_charge_on"] = str(error)
    return values, errors


def show_subscription_form(values, errors, subscription=None):
    creating = subscription is None
    return render_template(
        "subscription_form.html", section="subscriptions", values=values, errors=errors,
        title="Новая подписка" if creating else "Изменить подписку",
        subscription=subscription,
    ), 422 if errors else 200


@bp.route("/subscriptions/new", methods=("GET", "POST"))
def new_subscription():
    if request.method == "POST":
        values, errors = validate_subscription(request.form, creating=True)
        if errors:
            return show_subscription_form(values, errors)
        db = get_db()
        with transaction(db):
            insert_subscription(db, values, g.today)
        flash("Подписка добавлена.", "success")
        return redirect(url_for(".subscriptions"), code=303)

    values = {
        "name": "",
        "category": "",
        "amount": "",
        "period": "month",
        "first_charge_on": g.today.isoformat(),
        "active": True,
    }
    return show_subscription_form(values, {})


@bp.route("/subscriptions/<int:identifier>/edit", methods=("GET", "POST"))
def change_subscription(identifier):
    subscription = subscription_record(identifier)
    if request.method == "POST":
        values, errors = validate_subscription(request.form, creating=False)
        if errors:
            return show_subscription_form(values, errors, subscription)
        db = get_db()
        with transaction(db):
            if not edit_subscription(db, identifier, values, g.today):
                abort(404)
        flash("Изменения сохранены.", "success")
        return redirect(url_for(".subscriptions"), code=303)

    rubles, pennies = divmod(subscription["amount_cents"], 100)
    values = {
        "name": subscription["name"],
        "category": subscription["category"],
        "amount": f"{rubles},{pennies:02d}",
    }
    return show_subscription_form(values, {}, subscription)


@bp.post("/subscriptions/<int:identifier>/activity")
def change_activity(identifier):
    action = request.form.get("activity")
    if action not in ("pause", "resume"):
        abort(400)
    db = get_db()
    with transaction(db):
        subscription = subscription_record(identifier)
        set_activity(db, subscription, action == "resume", g.today)
    message = "Подписка возобновлена." if action == "resume" else "Подписка приостановлена."
    flash(message, "success")
    return redirect(url_for(".subscriptions"), code=303)


@bp.route("/subscriptions/<int:identifier>/delete", methods=("GET", "POST"))
def delete_subscription(identifier):
    subscription = subscription_record(identifier)
    if request.method == "POST":
        if request.form.get("confirm") != "yes":
            abort(400)
        db = get_db()
        with transaction(db):
            if db.execute("DELETE FROM subscriptions WHERE id = ?", (identifier,)).rowcount != 1:
                abort(404)
        flash("Подписка и связанные платежи удалены.", "success")
        return redirect(url_for(".subscriptions"), code=303)
    return render_template(
        "subscription_delete.html", title="Удалить подписку", section="subscriptions",
        subscription=subscription,
    )


@bp.get("/calendar")
def calendar():
    filters = calendar_filters(request.args, g.today)
    view, month, status = filters["view"], filters["month"], filters["status"]
    if view == "upcoming":
        condition = "p.status = 'pending' AND p.scheduled_on BETWEEN ? AND ?"
        params = (g.today.isoformat(), add_days(g.today, 30).isoformat())
    elif view == "overdue":
        condition = "p.status = 'pending' AND p.scheduled_on < ?"
        params = (g.today.isoformat(),)
    else:
        condition = "p.scheduled_on BETWEEN ? AND ?"
        params = (month.isoformat(), month_end(month).isoformat())
        if status != "all":
            condition += " AND p.status = ?"
            params = (*params, status)

    rows = payment_rows(condition, params, "p.scheduled_on, p.id")
    groups = []
    for scheduled, group in groupby(rows, key=lambda row: row["scheduled_on"]):
        scheduled_date = date.fromisoformat(scheduled)
        groups.append((scheduled, WEEKDAYS[scheduled_date.weekday()], list(group)))
    return render_template(
        "calendar.html", title="Календарь", section="calendar", groups=groups, filters=filters,
        month=month_navigation(month),
    )


@bp.route("/payments/<int:identifier>/pay", methods=("GET", "POST"))
def pay(identifier):
    filters = calendar_filters(request.args if request.method == "GET" else request.form, g.today)
    back = calendar_link(filters)
    rows = payment_rows("p.id = ?", (identifier,), "p.id")
    if not rows:
        abort(404)
    payment = rows[0]
    if payment["status"] != "pending":
        flash("Этот платёж уже обработан.", "notice")
        return redirect(back, code=303)
    value = g.today.isoformat()
    error = None
    if request.method == "POST":
        value = request.form.get("paid_on", "")
        try:
            actual = parse_date(value)
            if actual > g.today:
                raise ValueError("Фактическая дата не может быть в будущем.")
        except ValueError as invalid_date:
            error = str(invalid_date)
        if error is None:
            db = get_db()
            with transaction(db):
                saved = settle_payment(db, identifier, "paid", actual)
            if saved:
                flash("Оплата отмечена.", "success")
            else:
                flash("Состояние платежа уже изменилось.", "notice")
            return redirect(back, code=303)
    return render_template(
        "payment_form.html", title="Отметить оплату", section="calendar", payment=payment,
        filters=filters, back=back, value=value, error=error,
    ), 422 if error else 200


@bp.post("/payments/<int:identifier>/skip")
def skip(identifier):
    db = get_db()
    with transaction(db):
        saved = settle_payment(db, identifier, "skipped")
    if saved:
        flash("Платёж отмечен как пропущенный.", "success")
    else:
        flash("Состояние платежа уже изменилось.", "notice")
    return redirect(calendar_link(calendar_filters(request.form, g.today)), code=303)


@bp.get("/expenses")
def expenses():
    month = selected_month(request.args.get("month"), g.today)
    rows = payment_rows(
        "p.status = 'paid' AND p.paid_on BETWEEN ? AND ?",
        (month.isoformat(), month_end(month).isoformat()),
        "p.paid_on DESC, p.id DESC",
    )
    return render_template(
        "expenses.html", title="Расходы", section="expenses", month=month_navigation(month),
        paid=paid_summary(month), chart=expenses_chart(month, 6), rows=rows,
    )
