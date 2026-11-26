import unittest
from datetime import date

from aurea.domain import money, normalized_cost, parse_date, parse_money, plan_dates


class DateRules(unittest.TestCase):
    def test_monthly_plan_preserves_the_original_day(self):
        for year, february in ((2025, 28), (2024, 29)):
            with self.subTest(year=year):
                self.assertEqual(
                    list(plan_dates(date(year, 1, 31), "month", date(year, 3, 31))),
                    [date(year, 1, 31), date(year, 2, february), date(year, 3, 31)],
                )

    def test_yearly_plan_keeps_the_leap_day_anchor(self):
        self.assertEqual(
            list(plan_dates(date(2024, 2, 29), "year", date(2028, 2, 29))),
            [date(2024, 2, 29), date(2025, 2, 28), date(2026, 2, 28),
             date(2027, 2, 28), date(2028, 2, 29)],
        )

    def test_range_is_inclusive_and_excludes_earlier_occurrences(self):
        self.assertEqual(
            list(plan_dates(date(2020, 1, 31), "month", date(2026, 4, 30), date(2026, 3, 31))),
            [date(2026, 3, 31), date(2026, 4, 30)],
        )
        self.assertEqual(
            list(plan_dates(date(2027, 1, 1), "month", date(2026, 12, 31))), [],
        )

    def test_dates_require_iso_format_and_valid_calendar_days(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for malformed in ("2026-02-29", "26-02-2026", "2026-2-3", ""):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                parse_date(malformed)


class MoneyRules(unittest.TestCase):
    def test_normalized_monthly_total(self):
        subscriptions = [
            {"period": "month", "amount_cents": 500_00},
            {"period": "year", "amount_cents": 1200_00},
        ]
        self.assertEqual(normalized_cost(subscriptions), 600_00)
        self.assertEqual(normalized_cost([]), 0)

    def test_fractional_annual_costs_are_rounded_after_summing(self):
        subscriptions = [{"period": "year", "amount_cents": 2}] * 3
        self.assertEqual(normalized_cost(subscriptions), 1)
        self.assertEqual(normalized_cost(subscriptions[:2]), 0)

    def test_exact_money_and_invalid_inputs(self):
        for raw, cents in (("500", 500_00), ("1200,09", 1200_09), ("8.7", 870), ("0,01", 1)):
            with self.subTest(raw=raw):
                self.assertEqual(parse_money(raw), cents)
        self.assertEqual(money(1200_09), "1\u202f200,09\u00a0₽")
        for invalid in ("0", "0,00", "-0,01", "NaN", "1e4", "1.234", "1000000000", ""):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_money(invalid)
