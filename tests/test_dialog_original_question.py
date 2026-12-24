"""
T6（#26）：バグ②「TYPE_3 の最初の質問が捨てられる」の修正テスト（AC3 / G1.3）。

以前は、TYPE_3 の1往復目の入力（例：「すき焼きで余ったクレソンどうしよう」）を
どこにも保存せず、検索クエリは問診の答え（ジャンル・用途）だけで作っていた。
そのため「すき焼き」という一番大事な手がかりが検索にもレポートにも届かなかった。
"""
import json

import pytest

FIRST_QUESTION = "すき焼きで余ったクレソンどうしよう"


class _RecordingRetriever:
    """検索に使われたクエリを記録する偽物（結果は空）"""

    def __init__(self):
        self.queries = []

    def invoke(self, query):
        self.queries.append(query)
        return []


@pytest.fixture()
def client_and_retriever(monkeypatch):
    from app import app as flask_app
    from app import rag

    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    retriever = _RecordingRetriever()
    monkeypatch.setattr(rag, "get_retriever", lambda: retriever)
    with flask_app.test_client() as c:
        c.get("/")
        yield c, retriever


def _run_dialog(client):
    """TYPE_3 の問診を最後まで進める（1往復目＝最初の質問、2往復目＝人数、3往復目＝ジャンルでレポート開始）"""
    responses = []
    for message in (FIRST_QUESTION, "2人", "和食"):
        responses.append(client.post("/chat_stream", json={"message": message}))
    return responses


# ---------------------------------------------------------------------------
# build_rag_query（dialog_engine.py）
# ---------------------------------------------------------------------------

def test_build_rag_query_puts_original_question_first():
    """1. 最初の質問があれば、検索クエリの先頭に置く"""
    from dialog_engine import build_rag_query

    query = build_rag_query({"genre": "和食", "usage": "副菜"}, original_question="すき焼きで余った")
    assert query.startswith("すき焼きで余った")
    assert query == "すき焼きで余った 和食 副菜"


def test_build_rag_query_without_original_question_keeps_old_behavior():
    """2. 最初の質問が無い（None）ときは、以前と同じ結果"""
    from dialog_engine import build_rag_query

    assert build_rag_query({"genre": "和食", "usage": "副菜"}) == "和食 副菜"
    assert build_rag_query({"genre": "和食"}, original_question=None) == "和食"
    assert build_rag_query({}) == "クレソン料理"


# ---------------------------------------------------------------------------
# /chat_stream の TYPE_3 分岐（app/routes/chat.py）
# ---------------------------------------------------------------------------

def test_search_query_contains_original_question(client_and_retriever):
    """3. 問診を終えてレポートが始まるとき、検索クエリに最初の質問（すき焼き）が入っている"""
    client, retriever = client_and_retriever
    responses = _run_dialog(client)

    assert all(r.status_code == 200 for r in responses)
    assert "__START_REPORT__" in responses[-1].get_data(as_text=True)
    assert len(retriever.queries) == 1
    assert "すき焼き" in retriever.queries[0]


def test_original_question_is_cleared_after_report_starts(client_and_retriever):
    """4. レポートが始まったら、session に最初の質問を残さない（次の相談に混ざらないように）"""
    client, _ = client_and_retriever
    _run_dialog(client)

    with client.session_transaction() as sess:
        assert "original_question" not in sess


def test_pending_report_has_original_question(client_and_retriever):
    """5. レポートの材料（pending_report の conditions）に最初の質問が入る（T7 でペルソナに渡す）"""
    client, _ = client_and_retriever
    responses = _run_dialog(client)

    with client.session_transaction() as sess:
        assert sess["pending_report"]["conditions"]["original_question"] == FIRST_QUESTION

    # 画面へ送る conditions（SSE の2行目の JSON）にも入っている
    lines = [line[len("data: "):] for line in responses[-1].get_data(as_text=True).splitlines()
             if line.startswith("data: ")]
    payload = json.loads(lines[1])
    assert payload["conditions"]["original_question"] == FIRST_QUESTION


def test_answers_during_dialog_skip_tool_selector(client_and_retriever):
    """
    6. バグ⑪（T6で発見）：問診中の答えは Tool Selector に回さない。
    以前は、ジャンルの質問に「和食」と答えると TYPE_1（和食の料理一覧）に分類され、
    問診が途中で切れてレポートまで進めなかった。
    """
    client, _ = client_and_retriever
    responses = _run_dialog(client)

    with client.session_transaction() as sess:
        assert sess["pending_report"]["conditions"]["genre"] == "和食"
        assert sess["pending_report"]["conditions"]["person_count"] == "2人"
    assert "に関するクレソン料理をご紹介します" not in responses[-1].get_data(as_text=True)
