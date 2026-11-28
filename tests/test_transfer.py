# Сквозные проверки импорта и экспорта CSV и JSON.
# Разные временные базы позволяют проверить реальный перенос, повторные загрузки и откат при ошибке.

import csv
import io
import json
import re
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from aurea import create_app
from aurea.db import get_db

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class TransferTests(unittest.TestCase):
    # Предсказуемая дата нужна, чтобы одинаково проверять расписание и фактические оплаты.
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.today = date(2026, 11, 26)
        self.app = self.new_app("source")
        self.client = self.app.test_client()

    # У каждого тестового экземпляра свой файл SQLite.
    def new_app(self, name):
        return create_app({
            "TESTING": True,
            "DATABASE": self.root / f"{name}.sqlite3",
            "SECRET_KEY": "tests-only",
            "TODAY": lambda: self.today,
        })

    # Токен берётся из формы раздела данных выбранного тестового клиента.
    def token(self, client, path="/data"):
        form = client.get(path).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', form)[1]

    # Отправляем байты через multipart-форму тем же маршрутом, что и браузер.
    def upload(self, client, filename, content):
        return client.post("/data/import", data={
            "csrf_token": self.token(client), "file": (io.BytesIO(content), filename),
        })

    # Вспомогательный метод проверяет имя вложения и возвращает его байты для сравнения.
    def download(self, client, file_format="json", activity="all"):
        result = client.get(f"/data/export?format={file_format}&activity={activity}")
        self.assertEqual(result.status_code, 200)
        self.assertIn(f'aurea-{activity}.{file_format}', result.headers["Content-Disposition"])
        return result.data

    # Типовая запись содержит подписку и оплату с фактической датой в другом месяце.
    def fixture(self, key="example", **changes):
        return {
            "version": 1,
            "subscriptions": [{
                "key": key, "name": "Учёт", "category": "Учебная", "period": "month",
                "first_charge_on": "2026-08-31", "amount": "500.01", "active": True, **changes,
            }],
            "payments": [{
                "key": key, "scheduled_on": "2026-09-30", "paid_on": "2026-10-01",
                "amount": "470.12", "status": "paid",
            }],
        }

    # Структура из Python кодируется в JSON перед проверкой веб-импорта.
    def upload_json(self, snapshot, client=None):
        return self.upload(client or self.client, "test.json", json.dumps(snapshot).encode())

    # Оба учебных файла создают одинаковый набор и корректно загружаются повторно.
    def test_demo_files_and_repeat_import(self):
        destinations = []
        for file_format in ("csv", "json"):
            app = self.new_app(file_format)
            client = app.test_client()
            downloaded = client.get(f"/data/examples/demo.{file_format}")
            self.addCleanup(downloaded.close)
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(downloaded.data, (EXAMPLES / f"demo.{file_format}").read_bytes())
            first = self.upload(client, f"demo.{file_format}", downloaded.data)
            self.assertEqual(first.status_code, 303)
            before = self.download(client)
            second = self.upload(client, f"demo.{file_format}", downloaded.data)
            self.assertEqual(second.status_code, 303)
            self.assertEqual(self.download(client), before)
            snapshot = json.loads(before)
            self.assertEqual(len(snapshot["subscriptions"]), 8)
            self.assertTrue(all(row["is_demo"] for row in snapshot["subscriptions"]))
            self.assertTrue(any(row["status"] == "paid" for row in snapshot["payments"]))
            self.assertIn("Учебные данные", client.get("/").get_data(as_text=True))
            destinations.append(snapshot)
        self.assertEqual(*destinations)

    # Перенос через CSV сохраняет суммы, историю, исходный текст и безопасное представление в таблице.
    def test_csv_round_trip_preserves_amount_history_and_escapes_formulas(self):
        snapshot = self.fixture(name="=1+1", category="'Оригинал")
        self.assertEqual(self.upload_json(snapshot).status_code, 303)

        csv_export = self.download(self.client, "csv")
        self.assertTrue(csv_export.startswith(b"\xef\xbb\xbf"))
        csv_rows = list(csv.DictReader(io.StringIO(csv_export.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(csv_rows[0]["name"], "'=1+1")
        self.assertEqual(csv_rows[0]["category"], "''Оригинал")

        destination = self.new_app("destination").test_client()
        self.assertEqual(self.upload(destination, "transfer.csv", csv_export).status_code, 303)
        self.assertEqual(self.download(destination), self.download(self.client))
        october = destination.get("/expenses?month=2026-10").get_data(as_text=True)
        self.assertIn("470,12\u00a0₽", october)
        self.assertIn("2026-10-01", october)

    # Выгрузка по статусу включает только выбранные подписки и связанные платежи.
    def test_filter_exports_only_selected_subscriptions_and_their_payments(self):
        self.assertEqual(self.upload_json(self.fixture("active")).status_code, 303)
        self.assertEqual(self.upload_json(self.fixture("paused", active=False)).status_code, 303)
        for activity in ("active", "paused"):
            for file_format in ("csv", "json"):
                with self.subTest(activity=activity, file_format=file_format):
                    content = self.download(self.client, file_format, activity)
                    if file_format == "json":
                        snapshot = json.loads(content)
                        rows = snapshot["subscriptions"] + snapshot["payments"]
                    else:
                        rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))
                    self.assertGreater(len(rows), 1)
                    self.assertEqual({row["key"] for row in rows}, {activity})

    # Ошибка указывает строку и отменяет загрузку предыдущих корректных записей.
    def test_csv_reports_bad_row_without_partial_import(self):
        headers = "type,key,name,category,amount,period,first_charge_on,active"
        good = "subscription,good,Название,Досуг,500.02,year,2026-11-24,true"
        bad = "subscription,bad,Название,Досуг,-100,year,2026-11-24,true"
        content = f"{headers}\n{good}\n{bad}\n".encode()
        response = self.upload(self.client, "inputs.csv", content)
        self.assertEqual(response.status_code, 422)
        self.assertIn("Строка 3.", response.get_data(as_text=True))
        self.assertEqual(json.loads(self.download(self.client))["subscriptions"], [])

    # Конфликт с сохранённым платежом откатывает импорт остальных записей.
    def test_conflicting_payment_does_not_overwrite_or_add_other_rows(self):
        original = self.fixture()
        self.assertEqual(self.upload_json(original).status_code, 303)
        before = self.download(self.client)
        attempt = self.fixture("additional")
        attempt["payments"].append({**original["payments"][0], "amount": "1.22"})
        response = self.upload_json(attempt)
        self.assertEqual(response.status_code, 422)
        self.assertIn("Платёж №2.", response.get_data(as_text=True))
        self.assertEqual(self.download(self.client), before)

    # Неверная ссылка на подписку, плановая дата или будущая дата оплаты приводят к откату.
    def test_unknown_subscription_and_date_off_anchor_rejected_atomically(self):
        for changes, message in (
            ({"scheduled_on": "2026-09-29"}, "Плановая дата не совпадает"),
            ({"key": "missing"}, "Подписка с таким ключом не найдена"),
            ({"paid_on": "2026-11-27"}, "сегодня или раньше"),
        ):
            with self.subTest(changes=changes):
                snapshot = self.fixture()
                snapshot["payments"][0].update(changes)
                response = self.upload_json(snapshot)
                self.assertEqual(response.status_code, 422)
                self.assertIn(message, response.get_data(as_text=True))
                self.assertEqual(json.loads(self.download(self.client))["subscriptions"], [])

    # У формы импорта есть собственный лимит размера и обычная проверка CSRF.
    def test_import_requires_csrf_and_accepts_files_bigger_than_regular_forms(self):
        without_token = self.client.post("/data/import", data={
            "file": (io.BytesIO(b"{}"), "no-token.json"),
        })
        self.assertEqual(without_token.status_code, 400)
        file = json.dumps(self.fixture()).encode() + b" " * (70 * 1024)
        self.assertEqual(self.upload(self.client, "large.json", file).status_code, 303)

    # Запуск со старой базой добавляет стабильные ключи для обмена.
    def test_backfill_stable_ids_for_older_database(self):
        self.assertEqual(self.upload_json(self.fixture()).status_code, 303)
        with self.app.app_context():
            connection = get_db()
            connection.execute("DROP TABLE subscription_keys")
        restarted = self.new_app("source")
        before = json.loads(self.download(restarted.test_client()))
        later = json.loads(self.download(self.new_app("source").test_client()))
        self.assertEqual(before, later)
        self.assertEqual(len(before["subscriptions"]), 1)
        self.assertEqual(before["subscriptions"][0]["name"], "Учёт")
        self.assertTrue(any(row["status"] == "paid" for row in before["payments"]))

    # После переноса известная граница расписания сохраняет пропущенные дни.
    def test_snapshot_preserves_a_gap_in_the_schedule(self):
        snapshot = self.fixture()
        snapshot["subscriptions"][0]["generated_through"] = "2027-11-26"
        self.assertEqual(self.upload_json(snapshot).status_code, 303)
        before = json.loads(self.download(self.client))
        self.assertEqual(before["payments"], snapshot["payments"])
        self.today = date(2026, 12, 31)
        after = json.loads(self.download(self.client))
        self.assertEqual([row["scheduled_on"] for row in after["payments"]],
                         ["2026-09-30", "2027-11-30", "2027-12-31"])
