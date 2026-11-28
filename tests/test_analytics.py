# Проверки данных, из которых строятся графики.
# Фиксированная история SQLite позволяет сравнить месяцы, суммы и доли независимо от даты запуска.

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from aurea import create_app
from aurea.analytics import category_breakdown, spending_history, upcoming_forecast
from aurea.db import get_db
from aurea.domain import store_subscription


class AnalyticsTests(unittest.TestCase):
    # Каждый тест получает новую временную базу и подключение в контексте Flask.
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        app = create_app({"DATABASE": Path(temporary.name) / "analytics.sqlite3"})
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.db = get_db()

    # Записываем минимальную подписку с нужной периодичностью для контролируемых данных.
    def subscription(self, period):
        return store_subscription(self.db, {
            "name": period,
            "category": "Учёт",
            "amount_cents": 10000,
            "period": period,
            "first_charge_on": "2025-01-01",
            "active": True,
        })

    # Заполняем только те платежи, которые нужны для проверки выбранного сценария.
    def payment(self, subscription, scheduled, amount, status="pending", paid_on=None):
        self.db.execute(
            """
            INSERT INTO payments (subscription_id, scheduled_on, amount_cents, status, paid_on)
            VALUES (?, ?, ?, ?, ?)
            """,
            (subscription, scheduled, amount, status, paid_on),
        )

    # История учитывает фактический месяц оплаты, даже если платёж был запланирован раньше.
    def test_history_covers_twelve_months_and_uses_actual_date(self):
        monthly = self.subscription("month")
        self.payment(monthly, "2026-08-01", 75050, "paid", "2026-11-01")
        self.payment(monthly, "2026-11-01", 10500, "pending")
        self.payment(monthly, "2026-10-01", 25000, "skipped")
        self.payment(monthly, "2025-11-01", 10000, "paid", "2025-11-30")

        points = spending_history(self.db, date(2026, 11, 1))
        self.assertEqual(len(points), 12)
        self.assertEqual([point["month"] for point in (points[0], points[-1])], ["2025-12", "2026-11"])
        self.assertEqual([point["amount"] for point in points], [0] * 11 + [75050])
        self.assertEqual(points[-1]["formatted"], "750,50\u00a0₽")

    # В шестимесячное окно входят только ещё ожидаемые платежи с сегодняшнего дня.
    def test_forecast_excludes_overdue_and_settled_past_and_future(self):
        monthly = self.subscription("month")
        yearly = self.subscription("year")
        self.payment(monthly, "2026-11-25", 50000)
        self.payment(monthly, "2026-11-26", 10000)
        self.payment(monthly, "2026-12-01", 12000, "paid", "2026-11-18")
        self.payment(yearly, "2027-03-01", 96000)
        self.payment(monthly, "2027-04-30", 15000)
        self.payment(yearly, "2027-04-02", 50000, "skipped")
        self.payment(monthly, "2027-05-01", 20000)

        points = upcoming_forecast(self.db, date(2026, 11, 26))
        self.assertEqual([point["month"] for point in points],
                         ["2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"])
        self.assertEqual([point["total"] for point in points], [10000, 0, 0, 0, 96000, 15000])
        self.assertEqual((points[4]["monthly"], points[4]["yearly"]), (0, 96000))

    # Мелкие категории сворачиваются в остаток, а итоговая сумма сохраняется.
    def test_category_shares_and_grouping(self):
        rows = [{"category": f"Категория {number}", "amount_cents": 10000} for number in range(8)]
        rows.append({"category": "Категория 1", "amount_cents": 10000})
        result = category_breakdown(rows)
        self.assertEqual(len(result), 7)
        self.assertEqual(result[0]["label"], "Категория 1")
        self.assertEqual(result[0]["share"], "22,22%")
        self.assertEqual(result[-1]["label"], "Остальные категории")
        self.assertEqual(result[-1]["amount"], 20000)
        self.assertEqual(sum(category["amount"] for category in result), 90000)
        self.assertEqual(category_breakdown([]), [])
