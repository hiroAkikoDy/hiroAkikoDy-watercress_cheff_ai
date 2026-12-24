import json
import logging
import os
import time
import uuid

from flask import Blueprint, Response, jsonify, render_template, request, session

# 部品は値で import せず、rag.get_retriever() などの関数経由で毎回取る（バグ①の修正）
from app import rag
from app.errors import error_response
from tool_selector import classify, get_type0_response, match_type1
from dialog_engine import (
    get_next_question, extract_condition,
    build_rag_query, get_current_question_key, is_complete,
)

logger = logging.getLogger(__name__)

chat_bp = Blueprint("chat", __name__)

MAX_INPUT_LENGTH = 500

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class RateLimitError(Exception):
    """LLM のレート制限でリトライを使い切った（利用者には「混み合っています」と返す）"""


@chat_bp.route("/")
def index():
    session.clear()
    session["session_id"] = str(uuid.uuid4())
    session["messages"] = []
    # スナップショットは起動時に読み込み済み（読めなければ起動自体が止まる）ので、ここでの確認は不要
    return render_template("index.html")


@chat_bp.route("/chat", methods=["POST"])
def chat():
    try:
        data = request.json
        user_message = (data.get("message", "") if data else "").strip()

        if not user_message:
            return jsonify({"error": "メッセージが空です"}), 400
        if len(user_message) > MAX_INPUT_LENGTH:
            return jsonify({"error": f"メッセージは{MAX_INPUT_LENGTH}文字以内で入力してください"}), 400

        if "messages" not in session:
            session["messages"] = []

        messages = session["messages"]
        if len(messages) > 10:
            messages = messages[-10:]

        messages.append({"role": "user", "content": user_message})

        max_retries = int(os.getenv("LLM_MAX_RETRIES", "4"))
        assistant_message = None
        source_docs = []

        for attempt in range(max_retries):
            try:
                t0 = time.time()
                source_docs = rag.get_retriever().invoke(user_message)
                response = rag.get_chain().invoke(user_message)
                elapsed = time.time() - t0
                logger.info("LLM応答取得: %.2fs", elapsed)

                if hasattr(response, "content"):
                    assistant_message = response.content or getattr(
                        response, "reasoning_content", None
                    )
                else:
                    assistant_message = response

                if assistant_message:
                    break

            except Exception as e:
                error_str = str(e)
                is_rate_limit = "429" in error_str or "Rate limit" in error_str

                if attempt < max_retries - 1:
                    wait_time = min(2 ** (attempt + 2), 30) if is_rate_limit else min(2 ** attempt, 8)
                    logger.warning(
                        "リトライ %d/%d: %s",
                        attempt + 1, max_retries, error_str,
                    )
                    time.sleep(wait_time)
                else:
                    if is_rate_limit:
                        raise RateLimitError() from e
                    raise

        if not assistant_message:
            logger.error("/chat: LLMの応答が空でした")
            return error_response("no_reply", 500)

        messages.append({"role": "assistant", "content": assistant_message})
        session["messages"] = messages
        session.modified = True

        sources = []
        for doc in source_docs:
            sources.append(
                {
                    "content": doc.page_content,
                    "region": doc.metadata.get("region", "不明"),
                    "season": doc.metadata.get("season", "不明"),
                    "use_case": doc.metadata.get("use_case", "不明"),
                }
            )

        return jsonify(
            {"reply": assistant_message, "sources": sources, "message_count": len(messages)}
        )

    except RateLimitError:
        logger.exception("/chat: レート制限でリトライを使い切りました")
        return error_response("rate_limit", 503)
    except Exception:
        # 例外の詳細はログにだけ残し、利用者には決まった文を返す（バグ⑦）
        logger.exception("Error in /chat")
        return error_response("internal", 500)


@chat_bp.route("/chat_stream", methods=["POST"])
def chat_stream():
    try:
        data = request.json
        user_message = (data.get("message", "") if data else "").strip()
        if not user_message:
            return jsonify({"error": "メッセージが空です"}), 400
        if len(user_message) > MAX_INPUT_LENGTH:
            return jsonify({"error": f"メッセージは{MAX_INPUT_LENGTH}文字以内で入力してください"}), 400

        if "messages" not in session:
            session["messages"] = []

        messages = session["messages"]
        if len(messages) > 10:
            messages = messages[-10:]

        messages.append({"role": "user", "content": user_message})

        _t0, _t1 = rag.get_tool_maps()
        if session.get("dialog_turn", 0) > 0:
            # 問診中（TYPE_3 の2往復目以降）の入力は「質問への答え」なので、Tool Selector に回さない。
            # 以前は「和食」と答えると TYPE_1（和食の料理一覧）に分類され、問診が途中で切れていた（バグ⑪）
            tool_type = "TYPE_3"
        else:
            tool_type = classify(user_message, _t0, _t1)
        logger.info("Tool Selector: %s ← 「%s」", tool_type, user_message[:20])

        if tool_type == "TYPE_0":
            response_text = get_type0_response(user_message, _t0)
            messages.append({"role": "assistant", "content": response_text})
            session["messages"] = messages
            session.modified = True
            def generate_type0():
                yield f"data: {response_text}\n\n"
            return Response(generate_type0(), mimetype="text/event-stream", headers=SSE_HEADERS)

        if tool_type == "TYPE_1":
            # スナップショットのメタデータで絞り込む。0件なら下の TYPE_3 へ進む（バグ⑩：以前は None を返して500）
            pattern = match_type1(user_message, _t1) or {}
            texts = rag.find_type1_dishes(pattern)
            logger.info("TYPE_1 %s → %d件", pattern.get("param"), len(texts))
            if texts:
                type1_response = rag.format_type1_response(pattern["param"], texts)
                messages.append({"role": "assistant", "content": type1_response})
                session["messages"] = messages
                session.modified = True
                def generate_type1():
                    for char in type1_response:
                        yield f"data: {char}\n\n"
                return Response(generate_type1(), mimetype="text/event-stream", headers=SSE_HEADERS)

        # ここに来るのは TYPE_3 と、TYPE_1 で0件だった場合（どちらも対話で条件を集める）
        dialog_conditions = session.get("dialog_conditions", {})
        dialog_turn = session.get("dialog_turn", 0)

        if dialog_turn == 0:
            # 1往復目の入力＝お客さんの最初の質問。検索とレポートの一番の手がかりなので保存する（バグ②）
            session["original_question"] = user_message
        original_question = session.get("original_question")

        current_key = get_current_question_key(dialog_conditions)
        if current_key and dialog_turn > 0:
            dialog_conditions[current_key] = extract_condition(
                current_key, user_message
            )

        dialog_turn += 1
        session["dialog_conditions"] = dialog_conditions
        session["dialog_turn"] = dialog_turn
        session.modified = True

        if not is_complete(dialog_conditions, dialog_turn):
            next_q = get_next_question(dialog_conditions)
            messages.append({"role": "assistant", "content": next_q})
            session["messages"] = messages
            session.modified = True

            def generate_question():
                yield f"data: {next_q}\n\n"

            return Response(generate_question(), mimetype="text/event-stream", headers=SSE_HEADERS)

        rag_query = build_rag_query(dialog_conditions, original_question)
        logger.info("TYPE_3 RAG検索クエリ: %s", rag_query)

        # レポートの材料に最初の質問を入れる（ペルソナのプロンプトへの反映は T7）
        if original_question:
            dialog_conditions["original_question"] = original_question

        # 問診を終えたので、次の相談に前の条件や質問が混ざらないよう session から消す
        session.pop("dialog_conditions", None)
        session.pop("original_question", None)
        session["dialog_turn"] = 0
        session.modified = True

        try:
            source_docs = rag.get_retriever().invoke(rag_query)
            rag_context = rag.format_docs(source_docs)
        except Exception:
            logger.exception("TYPE_3 RAG検索エラー")
            rag_context = "（データ取得に失敗しました）"

        conditions_json = json.dumps(
            {"rag_context": rag_context, "conditions": dialog_conditions},
            ensure_ascii=False
        )

        session["pending_report"] = {
            "rag_context": rag_context,
            "conditions": dialog_conditions,
        }
        session.modified = True

        def generate_report_start():
            yield "data: __START_REPORT__\n\n"
            yield f"data: {conditions_json}\n\n"

        return Response(generate_report_start(), mimetype="text/event-stream", headers=SSE_HEADERS)

    except Exception:
        logger.exception("Error in /chat_stream")
        return error_response("internal", 500)


@chat_bp.route("/reset", methods=["POST"])
def reset():
    from app.cache import report_cache
    sid = session.get("session_id", "")
    if sid:
        report_cache.delete(sid)
    session.clear()
    session["messages"] = []
    return jsonify({"status": "ok"})
