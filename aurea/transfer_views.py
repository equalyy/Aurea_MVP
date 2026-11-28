# HTTP-маршруты раздела «Данные».
# Здесь обрабатываются файлы и ответы браузеру. Правила чтения и записи находятся в transfer.py.

from pathlib import Path

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, send_from_directory, url_for

from .db import get_db
from .transfer import (
    ACTIVITY_FILTERS,
    UPLOAD_LIMIT,
    ImportFailure,
    decode_records,
    encode_records,
    export_records,
    import_records,
)
from .views import open_tracker

# Все адреса раздела начинаются с /data и используют общую подготовку даты и расписания.
bp = Blueprint("transfer", __name__, url_prefix="/data")
bp.before_request(open_tracker)
FORMATS = {"csv": "text/csv", "json": "application/json"}
EXAMPLES = {"demo.csv", "demo.json", "subscriptions-template.csv"}
EXAMPLES_DIR = Path(__file__).resolve().parents[1] / "examples"


# Общий шаблон отображает ошибки импорта и кнопку закрытия при переносном запуске.
def show_transfer(errors=None, status=200):
    return render_template(
        "data.html", title="Данные", section="data", errors=errors or [],
        activity_filters=ACTIVITY_FILTERS, desktop_mode="desktop_shutdown" in current_app.extensions,
    ), status


# Главная страница раздела показывает формы импорта и экспорта.
@bp.get("")
def index():
    return show_transfer()


# Проверяем наличие, расширение и размер файла, затем передаём содержимое на разбор.
@bp.post("/import")
def upload():
    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        return show_transfer(["Выберите файл CSV или JSON."], status=422)
    file_format = Path(uploaded.filename).suffix.lower().lstrip(".")
    if file_format not in FORMATS:
        return show_transfer(["Выберите файл с расширением .csv или .json."], status=422)
    payload = uploaded.stream.read(UPLOAD_LIMIT + 1)
    if len(payload) > UPLOAD_LIMIT:
        return show_transfer(["Выберите файл размером до 16 МБ."], status=413)
    try:
        subscriptions, payments = decode_records(payload, file_format, g.today)
        added_subscriptions, added_payments = import_records(get_db(), subscriptions, payments, g.today)
    except ImportFailure as error:
        return show_transfer(error.issues, status=422)

    # В результате различаем добавленные записи и успешную повторную загрузку тех же данных.
    if added_subscriptions or added_payments:
        flash(f"Импорт завершён. Добавлено подписок: {added_subscriptions}. Платежей из файла: {added_payments}.", "success")
    else:
        flash("Все записи из файла уже есть в базе.", "notice")
    return redirect(url_for(".index"), code=303)


# Разрешённые формат и фильтр передаются в экспорт, результат скачивается как вложение.
@bp.get("/export")
def download():
    file_format = request.args.get("format", "csv")
    activity = request.args.get("activity", "all")
    if file_format not in FORMATS or activity not in ACTIVITY_FILTERS:
        abort(400)
    records = export_records(get_db(), activity)
    return Response(
        encode_records(records, file_format),
        content_type=f"{FORMATS[file_format]}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="aurea-{activity}.{file_format}"',
            "Cache-Control": "no-store",
        },
    )


# По этому адресу доступны только конкретные учебные файлы из каталога examples.
@bp.get("/examples/<name>")
def example(name):
    if name not in EXAMPLES:
        abort(404)
    return send_from_directory(EXAMPLES_DIR, name, as_attachment=True)
