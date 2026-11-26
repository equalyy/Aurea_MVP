import os
import secrets
from pathlib import Path

from flask import Flask, abort, make_response, render_template, request
from flask_wtf.csrf import CSRFError, CSRFProtect

from . import db, demo, transfer_views, views
from .domain import date_label, money, moscow_today
from .transfer import UPLOAD_LIMIT


def create_app(config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=os.environ.get("AUREA_DATABASE") or Path(app.instance_path) / "aurea.sqlite3",
        SECRET_KEY=os.environ.get("AUREA_SECRET_KEY") or secrets.token_hex(32),
        TODAY=moscow_today,
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if config:
        app.config.update(config)

    @app.before_request
    def apply_upload_limit():
        if request.endpoint == "transfer.upload":
            request.max_content_length = UPLOAD_LIMIT + 64 * 1024

    CSRFProtect(app)
    app.teardown_appcontext(db.close_db)
    app.register_blueprint(views.bp)
    app.register_blueprint(transfer_views.bp)
    app.cli.add_command(demo.seed_demo)
    app.add_template_filter(money)
    app.add_template_filter(date_label)

    @app.errorhandler(CSRFError)
    def expired_form(error):
        return render_template(
            "error.html", code=400, heading="Обновите форму",
            detail="Сессия формы истекла. Откройте нужный раздел заново и повторите действие.",
        ), 400

    @app.errorhandler(400)
    def invalid_request(error):
        return render_template(
            "error.html", code=400, heading="Действие не выполнено",
            detail="Откройте нужный раздел и повторите действие через форму.",
        ), 400

    @app.errorhandler(413)
    def upload_too_large(error):
        if request.endpoint == "transfer.upload":
            return transfer_views.show_transfer(["Выберите файл размером до 16 МБ."], status=413)
        return render_template(
            "error.html", code=413, heading="Слишком большой запрос",
            detail="Сократите объём данных и попробуйте снова.",
        ), 413

    @app.errorhandler(404)
    def page_missing(error):
        return render_template(
            "error.html", code=404, heading="Страница не найдена",
            detail="Возможно, запись была удалена или ссылка устарела.",
        ), 404

    @app.post("/desktop/close")
    def close_desktop():
        shutdown = app.extensions.get("desktop_shutdown")
        if shutdown is None:
            abort(404)
        response = make_response(render_template("desktop_closed.html"))
        response.call_on_close(shutdown)
        return response

    with app.app_context():
        db.init_db()
    return app
