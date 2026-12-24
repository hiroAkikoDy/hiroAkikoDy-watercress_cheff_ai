"""
T5（#25）：本番の統合のテスト。

- AC5：/chat が検索結果つきで200を返す（バグ①：retriever が常に None だった）
- AC6：例外が起きても、応答本文に例外の文（str(e)）が出ない（バグ⑦）
- バグ⑩：TYPE_1 で0件のとき500にならず、TYPE_3（対話）へ進む
- AC7：本番コードが外部DB・spaCy・ローカル道具を import しない（全文検索：第7条）
- AC8：起動時の読み込みは1回だけ（統合）

実際の API（OpenAI・Z.ai）は呼ばない。
Embedding は「失敗する」偽物に差し替え、キーワード検索だけで動かす（G4.2 の経路）。
"""
import re
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# 例外の文に入れておく目印。これが応答に出たら「例外の文が漏れた」ことになる
SECRET_DETAIL = "INTERNAL-DETAIL-must-not-leak-1234"


class _FailingEmbedder:
    """Embedding が失敗した状態（None を返す）を再現する偽物"""

    def embed(self, text):
        return None


class _FakeChain:
    """RAG チェーンの代わり。LLM を呼ばずに決まった回答を返す"""

    def __init__(self, reply="クレソンのおひたしはいかがでしょう"):
        self.reply = reply
        self.calls = []

    def invoke(self, question):
        self.calls.append(question)
        return self.reply


class _RaisingChain:
    def invoke(self, question):
        raise RuntimeError(SECRET_DETAIL)


@pytest.fixture()
def client(monkeypatch):
    from app import app as flask_app
    from app import rag
    from app.snapshot import build_retriever

    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    # 検索部品は本物（スナップショット）。Embedding だけ失敗する偽物にする
    retriever = build_retriever(k=3, embedder=_FailingEmbedder())
    monkeypatch.setattr(rag, "get_retriever", lambda: retriever)
    monkeypatch.setattr(rag, "get_chain", lambda: _FakeChain())
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")  # リトライの待ち時間を発生させない

    with flask_app.test_client() as c:
        c.get("/")  # session_id を作る
        yield c


def _sse_text(response) -> str:
    """SSE の本文から data: の中身だけをつなげる"""
    body = response.get_data(as_text=True)
    return "".join(line[len("data: "):] for line in body.splitlines() if line.startswith("data: "))


# ---------------------------------------------------------------------------
# 1〜2：基本の画面と /chat（AC5・バグ①）
# ---------------------------------------------------------------------------

def test_index_returns_200(client):
    """1. / が200を返す（Neo4j の初期化を待たない）"""
    response = client.get("/")
    assert response.status_code == 200


def test_chat_returns_reply_with_sources(client):
    """2. AC5：/chat が回答と検索結果（出典）つきで200を返す"""
    response = client.post("/chat", json={"message": "すき焼きで余ったクレソンどうしよう"})
    assert response.status_code == 200
    data = response.get_json()
    assert data["reply"] == "クレソンのおひたしはいかがでしょう"
    assert len(data["sources"]) >= 1
    assert all("content" in s and "region" in s for s in data["sources"])


# ---------------------------------------------------------------------------
# 3〜5：例外の文を利用者に見せない（AC6・バグ⑦）
# ---------------------------------------------------------------------------

def test_chat_error_does_not_leak_exception(client, monkeypatch):
    """3. /chat で例外が起きても、本文に例外の文が出ない"""
    from app import rag
    monkeypatch.setattr(rag, "get_chain", lambda: _RaisingChain())

    response = client.post("/chat", json={"message": "クレソンのサラダ"})
    body = response.get_data(as_text=True)
    assert response.status_code == 500
    assert SECRET_DETAIL not in body
    assert "エラー" in response.get_json()["error"]


def test_chat_stream_error_does_not_leak_exception(client, monkeypatch):
    """4. /chat_stream で例外が起きても、本文に例外の文が出ない"""
    from app import rag

    def _boom():
        raise RuntimeError(SECRET_DETAIL)

    monkeypatch.setattr(rag, "get_tool_maps", _boom)

    response = client.post("/chat_stream", json={"message": "クレソンのサラダ"})
    body = response.get_data(as_text=True)
    assert response.status_code == 500
    assert SECRET_DETAIL not in body
    assert "エラー" in response.get_json()["error"]


def test_report_failure_does_not_leak_exception(client, monkeypatch):
    """5. レポート作成が失敗しても、/report_status の本文に例外の文が出ない"""
    import app.routes.report as report_module

    def _boom(rag_context, conditions):
        raise RuntimeError(SECRET_DETAIL)
        yield  # ジェネレーターにするため（実行されない）

    monkeypatch.setattr(report_module, "generate_multi_persona_report", _boom)
    # T7：生成はアレルギーの回答を締切まで待ってから始まるので、テストでは締切を短くする
    monkeypatch.setenv("ALLERGY_WAIT_SECONDS", "0.1")
    monkeypatch.setenv("ALLERGY_POLL_INTERVAL", "0.01")

    with client.session_transaction() as sess:
        sess["pending_report"] = {"rag_context": "", "conditions": {}}

    assert client.post("/start_report").status_code == 200

    status = None
    deadline = time.time() + 5
    while time.time() < deadline:
        response = client.get("/report_status")
        status = response.get_json()["status"]
        if status == "failed":
            break
        time.sleep(0.05)

    assert status == "failed"
    body = response.get_data(as_text=True)
    assert SECRET_DETAIL not in body


# ---------------------------------------------------------------------------
# 6〜8：Tool Selector の3つの分岐（TYPE_0・TYPE_1・バグ⑩）
# ---------------------------------------------------------------------------

def test_type0_returns_template(client):
    """6. TYPE_0（あいさつ）は辞書の定型文をそのまま返す"""
    from app import rag
    type0_map, _ = rag.get_tool_maps()

    response = client.post("/chat_stream", json={"message": "こんにちは"})
    assert response.status_code == 200
    assert _sse_text(response) == type0_map["こんにちは"]


def test_type1_hit_lists_dishes_from_snapshot(client):
    """7. TYPE_1 は地域を部分一致で絞り込む（料理データの地域は「フランス料理」の形）"""
    response = client.post("/chat_stream", json={"message": "フレンチで使いたい"})
    assert response.status_code == 200
    text = _sse_text(response)
    assert text.startswith("「フランス」に関するクレソン料理をご紹介します")
    assert "1. " in text and "3. " in text


def test_type1_zero_hits_falls_through_to_type3(client):
    """8. バグ⑩：TYPE_1 で0件（鍋料理はデータに無い）なら、500にせず TYPE_3 の問診へ進む"""
    from dialog_engine import get_next_question

    response = client.post("/chat_stream", json={"message": "鍋に入れてもいい？"})
    assert response.status_code == 200
    assert _sse_text(response) == get_next_question({})
    with client.session_transaction() as sess:
        assert sess["dialog_turn"] == 1


# ---------------------------------------------------------------------------
# 9：入力の上限（既存の挙動を維持）
# ---------------------------------------------------------------------------

def test_too_long_message_returns_400(client):
    """9. 500字を超える入力は400（/chat・/chat_stream とも）"""
    long_message = "あ" * 501
    assert client.post("/chat", json={"message": long_message}).status_code == 400
    assert client.post("/chat_stream", json={"message": long_message}).status_code == 400


# ---------------------------------------------------------------------------
# 10〜12：本番コードの構成（AC7・keepalive の撤去・AC8）
# ---------------------------------------------------------------------------

PRODUCTION_FILES = sorted(
    list((REPO_ROOT / "app").rglob("*.py"))
    + [REPO_ROOT / name for name in (
        "tool_selector.py", "dialog_engine.py", "persona_engine.py",
        "interviewer_engine.py", "wsgi.py",
    )]
)
FORBIDDEN_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(neo4j|langchain_neo4j|spacy|flask_httpauth|agents)\b",
    re.MULTILINE,
)


def test_production_code_has_no_forbidden_imports():
    """10. AC7・INV_19：本番コードは外部DB・spaCy・ローカル道具を import しない（全文検索）"""
    assert len(PRODUCTION_FILES) >= 8  # 検索対象が空になっていないことの確認
    offenders = []
    for path in PRODUCTION_FILES:
        for match in FORBIDDEN_IMPORT.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(REPO_ROOT)}: {match.group(0).strip()}")
    assert offenders == []


def test_keepalive_is_removed():
    """11. INV_5 廃止：keepalive のファイルも、起動する処理も残っていない"""
    import importlib.util
    import threading

    import app  # noqa: F401  # 起動処理を実行させる

    assert not (REPO_ROOT / "app" / "keepalive.py").exists()
    assert importlib.util.find_spec("app.keepalive") is None
    assert not any("keepalive" in t.name.lower() for t in threading.enumerate())
    assert not (REPO_ROOT / "app" / "routes" / "review.py").exists()


def test_startup_loads_snapshot_once():
    """12. AC8（統合）：起動処理と部品の取得を何度くり返しても、読み込みは1回だけ"""
    from app import rag
    from app.snapshot import reset_snapshot_for_tests, snapshot_load_count

    reset_snapshot_for_tests()
    rag.reset_for_tests()
    try:
        rag.initialize()
        for _ in range(100):
            rag.get_retriever()
            rag.get_tool_maps()
        assert snapshot_load_count() == 1
    finally:
        # 後のテストのために、通常の状態へ戻しておく
        reset_snapshot_for_tests()
        rag.reset_for_tests()
        rag.initialize()
