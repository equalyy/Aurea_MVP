# Сквозные проверки учёта подписок через тестовый клиент Flask.
# Тесты используют временный SQLite и отправляют формы с теми же токенами, что и браузер.

import re
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from aurea import create_app
from aurea.domain import money, shift_months


class TrackerTests(unittest.TestCase):
    # Дата тестов фиксирована и может меняться внутри сценария, например для проверки нового месяца.
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db_path = Path(temp.name) / "test.sqlite3"
        self.today = date(2026, 3, 31)
        self.config = {
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "test-only",
            "TODAY": lambda: self.today,
        }
        self.app = create_app(self.config)
        self.client = self.app.test_client()

    # Подключение для утверждений читает сохранённые данные независимо от HTTP-ответа.
    def query(self, sql, params=()):
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            return db.execute(sql, params).fetchall()

    # Извлекаем настоящий токен из формы, чтобы проверка CSRF работала и в тестах.
    def token(self, path):
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True))
        self.assertIsNotNone(token)
        return token[1]

    # Отправка может использовать токен с другой страницы, где находится соответствующая кнопка.
    def post(self, action, fields, token_from=None):
        return self.client.post(action, data={"csrf_token": self.token(token_from or action), **fields})

    # Вспомогательная форма создаёт типовую подписку с нужными конкретному тесту параметрами.
    def subscription(self, **overrides):
        fields = {
            "name": "Проверочная подписка", "category": "Учёт", "amount": "500",
            "first_charge_on": "2026-01-31", "period": "month", "active": "1",
        }
        response = self.post("/subscriptions/new", {**fields, **overrides})
        self.assertEqual(response.status_code, 303)
        return self.query("SELECT MAX(id) FROM subscriptions")[0][0]

    # Платежи индексируются по плановой дате, чтобы удобно проверять расписание.
    def payments(self, identifier):
        rows = self.query(
            "SELECT * FROM payments WHERE subscription_id = ? ORDER BY scheduled_on", (identifier,)
        )
        return {row["scheduled_on"]: row for row in rows}

    # Оплата проверяется через обычный маршрут с указанием фактической даты.
    def pay(self, payment, paid_on):
        return self.post(f"/payments/{payment['id']}/pay", {"paid_on": paid_on})

    # Форма пропуска берётся из помесячного календаря нужного платежа.
    def skip(self, payment):
        return self.post(
            f"/payments/{payment['id']}/skip",
            {"view": "month", "month": payment["scheduled_on"][:7]},
            token_from=f"/calendar?view=month&month={payment['scheduled_on'][:7]}",
        )

    # Повторные чтения сохраняют тот же график, а новый месяц достраивает горизонт.
    def test_subscriptions_and_rolling_horizon_are_idempotent(self):
        identifier = self.subscription()
        original = self.payments(identifier)
        self.assertEqual(len(original), 15)
        self.assertEqual(list(original)[:3], ["2026-01-31", "2026-02-28", "2026-03-31"])
        self.assertEqual(list(original)[-1], "2027-03-31")
        for endpoint in ("/", "/subscriptions", "/calendar?view=month", "/expenses", "/"):
            self.assertEqual(self.client.get(endpoint).status_code, 200)
        self.assertEqual(self.payments(identifier), original)

        self.today = date(2026, 4, 30)
        self.assertEqual(self.client.get("/").status_code, 200)
        extended = self.payments(identifier)
        self.assertEqual(len(extended), 16)
        self.assertIn("2027-04-30", extended)
        self.assertEqual({key: extended[key] for key in original}, original)

    # Два клиента одновременно открывают приложение и проверяют отсутствие дублей.
    def test_schedule_unique_even_with_simultaneous_reads(self):
        identifier = self.subscription()
        self.today = date(2026, 4, 30)
        barrier = Barrier(2)

        def open_overview():
            with self.app.test_client() as client:
                barrier.wait(timeout=5)
                return client.get("/").status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = [executor.submit(open_overview) for _ in range(2)]
            self.assertEqual([future.result(timeout=10) for future in pending], [200, 200])
        self.assertEqual(len(self.payments(identifier)), 16)
        count = self.query("SELECT COUNT(*) FROM payments WHERE subscription_id = ?", (identifier,))[0][0]
        self.assertEqual(count, 16)
        with sqlite3.connect(self.db_path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO payments (subscription_id, scheduled_on, amount_cents) VALUES (?, ?, ?)",
                (identifier, "2027-04-30", 500_00),
            )

    # Нагрузка рассчитывается отдельно от факта оплаты и учитывает только активные подписки.
    def test_load_and_paid_total_are_distinct(self):
        self.subscription(name="Месячная", amount="500")
        self.subscription(name="Годовая", amount="1200", period="year")
        self.subscription(name="На паузе", amount="9000", period="year", active="")
        overview = self.client.get("/").get_data(as_text=True)
        self.assertIn(f'<p class="hero-amount">{money(600_00)}</p>', overview)
        self.assertIn(f'<strong class="metric-value">{money(0)}</strong>', overview)

    # Списания на сегодня ещё не просрочены. Отмеченная оплата исчезает из просрочек.
    def test_overdue_is_strictly_before_today_and_paid_leaves_the_list(self):
        identifier = self.subscription(name="История", first_charge_on="2026-02-28", period="year")
        self.subscription(name="Списание сегодня", first_charge_on=self.today.isoformat())
        late = self.payments(identifier)["2026-02-28"]
        overdue = self.client.get("/calendar?view=overdue").get_data(as_text=True)
        self.assertIn("История", overdue)
        self.assertNotIn("Списание сегодня", overdue)
        self.assertEqual(self.pay(late, "2026-03-31").status_code, 303)
        updated = self.client.get("/calendar?view=overdue").get_data(as_text=True)
        self.assertIn("Просроченных платежей нет", updated)
        self.assertNotIn("История", updated)

    # Фактические оплаты первого и последнего дня месяца входят в его отчёт.
    def test_expenses_follow_actual_date_and_include_month_boundaries(self):
        identifier = self.subscription(amount="500,01")
        records = self.payments(identifier)
        self.assertEqual(self.pay(records["2026-01-31"], "2026-02-01").status_code, 303)
        self.assertEqual(self.pay(records["2026-03-31"], "2026-02-28").status_code, 303)
        february = self.client.get("/expenses?month=2026-02").get_data(as_text=True)
        march = self.client.get("/expenses?month=2026-03").get_data(as_text=True)
        self.assertIn(f'<p class="expense-amount">{money(1000_02)}</p>', february)
        self.assertIn(f'<p class="expense-amount">{money(0)}</p>', march)
        self.assertIn("2026-02-01", february)
        self.assertIn("2026-02-28", february)
        chart = self.client.get("/").get_data(as_text=True)
        self.assertIn(f"Февраль 2026: {money(1000_02)}", chart)

    # Новая цена влияет только на будущие ожидаемые списания.
    def test_amount_edit_preserves_past_today_and_settled_payments(self):
        identifier = self.subscription()
        original = self.payments(identifier)
        self.assertEqual(self.pay(original["2026-05-31"], "2026-03-31").status_code, 303)
        self.assertEqual(self.skip(original["2026-06-30"]).status_code, 303)
        response = self.post(
            f"/subscriptions/{identifier}/edit",
            {"name": "Обновлённая", "category": "Учёт", "amount": "765,43"},
        )
        self.assertEqual(response.status_code, 303)
        updated = self.payments(identifier)
        for scheduled in ("2026-01-31", "2026-02-28", "2026-03-31", "2026-05-31", "2026-06-30"):
            with self.subTest(scheduled=scheduled):
                self.assertEqual(updated[scheduled]["amount_cents"], 500_00)
        self.assertEqual(updated["2026-04-30"]["amount_cents"], 765_43)
        self.assertEqual(updated["2026-07-31"]["amount_cents"], 765_43)
        self.assertEqual(updated["2026-05-31"]["status"], "paid")
        self.assertEqual(updated["2026-06-30"]["status"], "skipped")

    # Пауза убирает будущие ожидаемые записи и сохраняет закрытые. Пропущенный период не восстанавливается.
    def test_pause_prunes_only_future_pending_and_resume_skips_elapsed_pause(self):
        identifier = self.subscription()
        original = self.payments(identifier)
        self.assertEqual(self.pay(original["2026-05-31"], "2026-03-31").status_code, 303)
        self.assertEqual(self.skip(original["2026-06-30"]).status_code, 303)
        action = f"/subscriptions/{identifier}/activity"
        self.assertEqual(self.post(action, {"activity": "pause"}, "/subscriptions").status_code, 303)
        self.client.get("/")
        self.assertEqual(
            list(self.payments(identifier)),
            ["2026-01-31", "2026-02-28", "2026-03-31", "2026-05-31", "2026-06-30"],
        )
        self.today = date(2026, 7, 31)
        self.assertEqual(self.post(action, {"activity": "resume"}, "/subscriptions").status_code, 303)
        updated = self.payments(identifier)
        self.assertIn("2026-07-31", updated)
        self.assertIn("2026-08-31", updated)
        self.assertNotIn("2026-04-30", updated)
        self.assertEqual(updated["2026-05-31"]["status"], "paid")
        self.assertEqual(updated["2026-06-30"]["status"], "skipped")

    # У изначально неактивной подписки план начинается не раньше возобновления.
    def test_initial_pause_does_not_generate_earlier_payments(self):
        identifier = self.subscription(active="")
        self.assertEqual(self.payments(identifier), {})
        endpoint = f"/subscriptions/{identifier}/activity"
        self.assertEqual(self.post(endpoint, {"activity": "resume"}, "/subscriptions").status_code, 303)
        self.assertEqual(next(iter(self.payments(identifier))), self.today.isoformat())

    # Вторая форма не перезаписывает уже сохранённый результат по тому же платежу.
    def test_settlement_conflict_preserves_first_status(self):
        identifier = self.subscription()
        target = self.payments(identifier)["2026-03-31"]
        skip_url = f"/payments/{target['id']}/skip"
        month = "/calendar?view=month&month=2026-03"
        pay_url = f"/payments/{target['id']}/pay"
        token_before_skip = self.token(pay_url)
        self.assertEqual(self.post(skip_url, {"view": "month", "month": "2026-03"}, month).status_code, 303)
        response = self.client.post(
            pay_url,
            data={"csrf_token": token_before_skip, "paid_on": "2026-03-31"},
        )
        self.assertEqual(response.status_code, 303)
        row = self.payments(identifier)["2026-03-31"]
        self.assertEqual(row["status"], "skipped")
        self.assertIsNone(row["paid_on"])

    # Неверные даты, суммы и токены отклоняются без частичной записи.
    def test_invalid_fields_and_csrf_leave_records_unchanged(self):
        identifier = self.subscription(name="Корректная запись")
        original = self.payments(identifier)
        response = self.post(
            "/subscriptions/new",
            {"name": "", "category": "", "amount": "-50", "period": "week", "first_charge_on": "2026-02-29"},
        )
        self.assertEqual(response.status_code, 422)
        for error in ("Укажите название.", "Укажите категорию.", "Укажите существующую дату.", "Выберите период"):
            self.assertIn(error, response.get_data(as_text=True))
        rejected = self.post(
            f"/subscriptions/{identifier}/edit", {"name": "Плохое изменение", "category": "Учёт", "amount": "0"}
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertIn("Сумма должна быть больше нуля.", rejected.get_data(as_text=True))
        self.assertEqual(self.pay(original["2026-03-31"], "2026-04-01").status_code, 422)
        self.assertEqual(self.client.post(f"/subscriptions/{identifier}/activity", data={"activity": "pause"}).status_code, 400)
        subscriptions = self.query("SELECT name, active, amount_cents FROM subscriptions")
        self.assertEqual([tuple(row) for row in subscriptions], [("Корректная запись", 1, 500_00)])
        self.assertEqual(self.payments(identifier), original)

    # Шаблон выводит введённое название как текст, а SQLite сохраняет его исходное значение.
    def test_user_text_is_escaped_and_kept_as_data(self):
        raw = "<script>alert('a')</script>"
        self.subscription(name=raw, category="Кино ' Абонемент")
        rendered = self.client.get("/subscriptions").get_data(as_text=True)
        self.assertNotIn(raw, rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertEqual(self.query("SELECT name FROM subscriptions")[0][0], raw)

    # Подтверждение удаляет только выбранную подписку и её платежи.
    def test_deletion_requires_confirmation_and_removes_linked_records(self):
        identifier = self.subscription()
        endpoint = f"/subscriptions/{identifier}/delete"
        self.assertEqual(self.client.get(endpoint).status_code, 200)
        self.assertTrue(self.payments(identifier))
        self.assertEqual(self.post(endpoint, {}).status_code, 400)
        self.assertTrue(self.payments(identifier))
        self.assertEqual(self.post(endpoint, {"confirm": "yes"}).status_code, 303)
        self.assertEqual(self.payments(identifier), {})
        self.assertEqual(self.query("SELECT id FROM subscriptions"), [])
        self.assertGreater(self.subscription(), identifier)

    # Новый экземпляр Flask читает те же подписки, статусы и итог из локальной базы.
    def test_restart_preserves_subscriptions_payment_statuses_and_totals(self):
        identifier = self.subscription(name="После перезапуска")
        target = self.payments(identifier)["2026-03-31"]
        self.assertEqual(self.pay(target, self.today.isoformat()).status_code, 303)
        restarted = create_app(self.config).test_client()
        self.assertIn("После перезапуска", restarted.get("/subscriptions").get_data(as_text=True))
        self.assertIn(
            f'<p class="expense-amount">{money(500_00)}</p>',
            restarted.get("/expenses?month=2026-03").get_data(as_text=True),
        )
        self.assertEqual(self.payments(identifier)["2026-03-31"]["status"], "paid")

    # Учебный набор добавляется один раз и сохраняет пользовательские записи.
    def test_demo_command_is_non_destructive_and_idempotent(self):
        self.subscription(name="Моя подписка", active="")
        runner = self.app.test_cli_runner()
        for _ in range(2):
            result = runner.invoke(args=["seed-demo"])
            self.assertEqual(result.exit_code, 0, result.output)
        subscriptions = self.query("SELECT name, period, is_demo FROM subscriptions ORDER BY id")
        self.assertEqual(len(subscriptions), 9)
        self.assertEqual(tuple(subscriptions[0]), ("Моя подписка", "month", 0))
        self.assertEqual({row["period"] for row in subscriptions[1:]}, {"month", "year"})
        self.assertTrue(all(row["is_demo"] for row in subscriptions[1:]))
        month_history = self.query(
            "SELECT DISTINCT substr(paid_on, 1, 7) FROM payments WHERE paid_on IS NOT NULL ORDER BY 1"
        )
        self.assertGreaterEqual(len(month_history), 3)
        earliest_actual = self.query("SELECT MIN(paid_on) FROM payments")[0][0]
        self.assertGreaterEqual(earliest_actual, shift_months(self.today, -3).isoformat())
        self.assertIn("Учебные данные", self.client.get("/").get_data(as_text=True))
        self.assertIn("Учебная запись", self.client.get("/subscriptions").get_data(as_text=True))
