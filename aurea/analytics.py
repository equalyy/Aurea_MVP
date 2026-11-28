# Серверные расчёты для линейного графика, прогноза и диаграммы категорий.
# На входе данные SQLite в копейках. На выходе точки, суммы и подписи для шаблонов и Chart.js.

from datetime import date

from .domain import MONTH_SHORT, anchored_date, money, month_end, month_index, month_label


# Строим последовательность первых чисел месяцев относительно опорной даты.
def month_range(anchor, first, last):
    index = month_index(anchor)
    return [
        anchored_date(offset, 1)
        for offset in range(max(0, index + first), min(month_index(date.max), index + last) + 1)
    ]


# Каждая точка содержит ключ YYYY-MM для ссылок и две подписи для графика и таблицы.
def month_point(month):
    return {"month": month.isoformat()[:7], "short": MONTH_SHORT[month.month - 1], "label": month_label(month)}


# Группируем оплаты по фактической дате за 12 месяцев, включая выбранный.
# Месяцы без оплат заполняются нулями. Интерфейс показывает последние 3, 6 или 12 точек.
def spending_history(db, month):
    months = month_range(month, -11, 0)
    rows = db.execute(
        """
        SELECT substr(paid_on, 1, 7) AS month, SUM(amount_cents) AS amount
        FROM payments WHERE status = 'paid' AND paid_on BETWEEN ? AND ?
        GROUP BY substr(paid_on, 1, 7)
        """,
        (months[0].isoformat(), month_end(month).isoformat()),
    )
    totals = {row["month"]: row["amount"] for row in rows}
    points = []
    for item in months:
        point = month_point(item)
        amount = totals.get(point["month"], 0)
        points.append({**point, "amount": amount, "formatted": money(amount), "current": item == month})
    return points


# В прогноз входят ожидаемые платежи с сегодняшнего дня до конца шестого месяца.
# Группировка по периоду подписки даёт отдельные серии для месячных и годовых списаний.
def upcoming_forecast(db, today):
    months = month_range(today, 0, 5)
    rows = db.execute(
        """
        SELECT substr(p.scheduled_on, 1, 7) AS month, s.period, SUM(p.amount_cents) AS amount
        FROM payments AS p JOIN subscriptions AS s ON s.id = p.subscription_id
        WHERE p.status = 'pending' AND p.scheduled_on BETWEEN ? AND ?
        GROUP BY substr(p.scheduled_on, 1, 7), s.period
        """,
        (today.isoformat(), month_end(months[-1]).isoformat()),
    )
    totals = {(row["month"], row["period"]): row["amount"] for row in rows}
    points = []
    for item in months:
        point = month_point(item)
        monthly = totals.get((point["month"], "month"), 0)
        yearly = totals.get((point["month"], "year"), 0)
        points.append({
            **point, "monthly": monthly, "yearly": yearly,
            "month_formatted": money(monthly), "year_formatted": money(yearly),
            "total": monthly + yearly,
        })
    return points


# Складываем суммы по категориям из выбранных платежей. Длинный список сворачивается в шесть категорий и остаток.
def category_breakdown(payments):
    totals = {}
    for payment in payments:
        category = payment["category"]
        totals[category] = totals.get(category, 0) + payment["amount_cents"]
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0].casefold()))
    if len(ordered) > 7:
        ordered = ordered[:6] + [("Остальные категории", sum(amount for _, amount in ordered[6:]))]
    total = sum(amount for _, amount in ordered)
    return [
        {"label": label, "amount": amount, "formatted": money(amount), "share": percentage(amount, total)}
        for label, amount in ordered
    ]


# Округляем долю до сотых процента целочисленной арифметикой.
def percentage(amount, total):
    hundredths = (amount * 10000 + total // 2) // total
    units, fraction = divmod(hundredths, 100)
    return f"{units},{fraction:02d}%"
