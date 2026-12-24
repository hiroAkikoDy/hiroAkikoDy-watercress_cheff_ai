"""
利用者向けのエラー応答（バグ⑦ / AC6 / design.md §2）。

以前は jsonify({"error": f"エラーが発生しました: {str(e)}"}) のように、
例外の文をそのまま画面に返していた。例外の文には、内部の構成や
外部サービスの応答が入ることがあり、利用者に見せるべきではない。

方針：
- 利用者には、ここで決めた日本語の文だけを返す
- 例外の詳細は、呼び出し側で logger.exception を使ってログに残す
"""
from flask import jsonify

USER_ERROR_MESSAGES: dict[str, str] = {
    "internal": "申し訳ありません。エラーが発生しました。時間をおいてもう一度お試しください。",
    "rate_limit": "ただいま混み合っています。しばらく待ってから再度お試しください。",
    "no_reply": "申し訳ありません。AIからの応答を取得できませんでした。もう一度お試しください。",
    "report_failed": "申し訳ありません。レポートの作成でエラーが発生しました。もう一度お試しください。",
}


def user_error(kind: str) -> str:
    """種類に応じた利用者向けの文を返す（知らない種類は internal 扱い）"""
    return USER_ERROR_MESSAGES.get(kind, USER_ERROR_MESSAGES["internal"])


def error_response(kind: str = "internal", status: int = 500):
    """Flask のルートから return する形（JSON 本文, ステータス）で返す"""
    return jsonify({"error": user_error(kind)}), status
