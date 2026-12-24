"""
レビュー画面をローカルで起動するスクリプト。
Render 本番とは独立して動作する。

使い方:
    python scripts/run_review_local.py
    → http://localhost:5001/review にアクセス
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

# sys.path 設定と .env 読み込みの後に読む必要があるため E402 を許可する
from app import create_app  # noqa: E402
from local_tools.review import bp  # noqa: E402  # T5で app/routes/ から移動（本番には登録しない）

app = create_app()
app.register_blueprint(bp)

if __name__ == "__main__":
    print("🌿 レビュー画面を起動します")
    print("   URL: http://localhost:5001/review")
    print(f"   USER: {os.getenv('REVIEW_USER', 'admin')}")
    print("   Ctrl+C で停止")
    app.run(host="127.0.0.1", port=5001, debug=True)
