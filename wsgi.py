import os

from dotenv import load_dotenv

load_dotenv()

if not os.getenv("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY環境変数が設定されていません。本番環境では必須です。")

# gunicorn が「wsgi:app」として読み込むための再エクスポート。
# ruff からは未使用に見える（F401）が、本番の起動点なので消してはいけない。
# SECRET_KEY の確認を先に行うため、import はこの位置に置く（E402）。
from app import app  # noqa: E402, F401  # __init__.pyでcreate_app + RAG初期化 + keepalive起動済み
