import logging
import logging.config
import os

from dotenv import load_dotenv

load_dotenv()

if not os.getenv("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY環境変数が設定されていません。本番環境では必須です。")

# .env の読み込みと SECRET_KEY の確認を、Flask の import より先に行うため E402 を許可する
from flask import Flask  # noqa: E402
from flask_wtf.csrf import CSRFProtect  # noqa: E402

LOGGING_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
    },
    "handlers": {
        "default": {
            "class": "logging.StreamHandler",
            "formatter": "default",
            "stream": "ext://sys.stdout",
        },
    },
    "root": {
        "level": "INFO",
        "handlers": ["default"],
    },
}

logging.config.dictConfig(LOGGING_CONFIG)

csrf = CSRFProtect()


def create_app():
    _template_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")
    _app = Flask(__name__, template_folder=_template_dir)
    _app.secret_key = os.getenv("SECRET_KEY")

    if os.getenv("RENDER"):
        _app.config.update(
            SESSION_COOKIE_SECURE=True,
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
        )

    csrf.init_app(_app)

    from app.routes.chat import chat_bp
    from app.routes.report import report_bp
    _app.register_blueprint(chat_bp)
    _app.register_blueprint(report_bp)

    return _app


app = create_app()

# app インスタンス生成後に初期化処理を読み込むため E402 を許可する（循環importの回避）
from app.rag import ensure_rag_system_initialized  # noqa: E402
from app.keepalive import start_keepalive  # noqa: E402

ensure_rag_system_initialized()
start_keepalive()
