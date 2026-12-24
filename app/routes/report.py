"""
レポート（シェフ・栄養士）とインタビューのルート。

【アレルギーを反映する流れ（バグ③ / design.md §3 案A / INV_17）】
  /start_report ── 状態を「作成中」にしてすぐ返す（INV_15）。裏のスレッドで生成を始める
     └ 生成スレッド：report_cache[sid]["interview"] にアレルギーの回答が入るのを最大30秒待つ
          ├ 回答あり（「なし」を含む）→ すぐ生成（「卵」なら使わない食材としてプロンプトへ）
          └ 締切 → 制約なしで生成し、冒頭に「アレルギー情報は反映されていません」と明記する
  /interviewer ── 回答を session ではなく report_cache[sid]["interview"] に保存する（サーバー側）
"""
import logging
import os
import threading
import time
import uuid

from flask import Blueprint, jsonify, request, session

from app.cache import report_cache
from app.errors import user_error
from interviewer_engine import build_enhanced_conditions
from persona_engine import generate_multi_persona_report

logger = logging.getLogger(__name__)

report_bp = Blueprint("report", __name__)

MAX_INPUT_LENGTH = 500
ALLERGY_NOT_REFLECTED_NOTICE = "アレルギー情報は反映されていません（回答の締切に間に合いませんでした）。"


def _allergy_wait_seconds() -> float:
    """アレルギーの回答を待つ最大秒数（INV_17 の締切）。テストでは短くする"""
    return float(os.getenv("ALLERGY_WAIT_SECONDS", "30"))


def _poll_interval() -> float:
    return float(os.getenv("ALLERGY_POLL_INTERVAL", "0.5"))


def wait_for_allergy(sid: str, timeout: float) -> tuple[dict, bool]:
    """
    サーバー側の保存先（report_cache）を見て、アレルギーの回答を最大 timeout 秒待つ。
    戻り値：(その時点のインタビュー回答, 締切までにアレルギーの回答があったか)
    session は読まない（裏のスレッドからは見えないため：バグ③の原因）。
    """
    deadline = time.monotonic() + timeout
    while True:
        interview = report_cache.get(sid, {}).get("interview", {})
        if "allergy" in interview:
            return dict(interview), True
        if time.monotonic() >= deadline:
            return dict(interview), False
        time.sleep(_poll_interval())


def _generate_report(sid: str, rag_context: str, conditions: dict, wait_seconds: float) -> None:
    """裏のスレッドで動く：アレルギーの回答を待ってからレポートを作る"""
    try:
        interview, answered = wait_for_allergy(sid, wait_seconds)
        enhanced = build_enhanced_conditions(conditions, interview)
        logger.info(
            "レポート生成開始: session_id=%s... アレルギー回答=%s 制約=%s",
            sid[:8], "あり" if answered else "締切", "あり" if enhanced.get("allergy") else "なし",
        )

        full_text = []
        for chunk in generate_multi_persona_report(rag_context, enhanced):
            token = chunk.replace("data: ", "").replace("\n\n", "")
            full_text.append(token)
        report = "".join(full_text).strip()
        if not answered:
            report = f"{ALLERGY_NOT_REFLECTED_NOTICE}\n\n{report}"

        report_cache.update(sid, status="done", report=report)
        logger.info("レポート生成完了: session_id=%s...", sid[:8])
    except Exception:
        # 例外の詳細はログにだけ残し、画面には決まった文を出す（バグ⑦）
        report_cache.update(sid, status="failed", report=user_error("report_failed"))
        logger.exception("レポート生成失敗: session_id=%s...", sid[:8])


@report_bp.route("/start_report", methods=["POST"])
def start_report():
    pending = session.get("pending_report")
    if not pending:
        return jsonify({"error": "レポート対象が見つかりません"}), 400
    rag_context = pending.get("rag_context", "")
    conditions = pending.get("conditions", {})
    session.pop("pending_report", None)
    session.modified = True

    sid = session.get("session_id") or str(uuid.uuid4())
    session["session_id"] = sid

    # スレッドを始める「前」に状態を作っておく。
    # 以前はスレッドの中で作っていたため、直後の /interviewer が「作成中ではない」と判断することがあった
    report_cache.set(sid, {"status": "generating", "report": "", "interview": {}})

    thread = threading.Thread(
        target=_generate_report,
        args=(sid, rag_context, conditions, _allergy_wait_seconds()),
        daemon=True,
    )
    thread.start()

    return jsonify({"status": "generating", "session_id": sid})


@report_bp.route("/report_status", methods=["GET"])
def report_status():
    sid = session.get("session_id", "")
    cache_entry = report_cache.get(sid, {})
    status = cache_entry.get("status", "not_found")
    report = cache_entry.get("report", "")

    if status == "done":
        report_cache.delete(sid)

    return jsonify({"status": status, "report": report})


@report_bp.route("/interviewer", methods=["POST"])
def interviewer_endpoint():
    import interviewer_engine

    data = request.json or {}
    user_answer = data.get("answer", "").strip()
    last_question_id = data.get("last_question_id", "")

    if len(user_answer) > MAX_INPUT_LENGTH:
        return jsonify({"error": f"回答は{MAX_INPUT_LENGTH}文字以内で入力してください"}), 400
    if len(last_question_id) > 64:
        return jsonify({"error": "無効なパラメータです"}), 400

    sid = session.get("session_id", "")
    cache_entry = report_cache.get(sid, {})
    if cache_entry.get("status") != "generating":
        return jsonify({
            "status": "report_done",
            "message": "レポートが完成しました！"
        })

    # 回答はサーバー側に保存する（生成スレッドが読めるように：バグ③）
    interview_conditions = dict(cache_entry.get("interview", {}))
    if user_answer and last_question_id:
        for q in interviewer_engine.INTERVIEW_QUESTIONS:
            if q["id"] == last_question_id:
                interview_conditions = report_cache.set_interview_answer(
                    sid, q["condition_key"], user_answer
                )
                break

    next_q = interviewer_engine.get_next_interview_question(interview_conditions)

    if not next_q:
        return jsonify({
            "status": "interview_done",
            "message": "ありがとうございます🌿レポートの準備ができたらお知らせします！"
        })

    bridge = ""
    if user_answer and last_question_id:
        try:
            bridge = interviewer_engine.generate_interviewer_response(
                last_question_id, user_answer, interview_conditions
            )
        except Exception:
            # 橋渡しのひとことは無くても進められるので、失敗しても質問は続ける
            logger.exception("インタビュアーのコメント生成に失敗")

    return jsonify({
        "status": "interviewing",
        "bridge": bridge,
        "next_question": next_q["question"],
        "next_question_id": next_q["id"],
    })
