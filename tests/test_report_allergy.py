"""
T7（#27）：バグ③「アレルギーがレポートに反映されない」の修正テスト（AC4 / UC3 / design.md §3 案A）。

以前の問題：
- レポート生成はインタビューより先に始まっていた
- インタビューの回答は session（ブラウザの Cookie）に入るだけで、
  別スレッドで動く生成処理からは見えなかった

修正後の流れ：
- 回答はサーバー側の report_cache[sid]["interview"] に保存する
- 生成スレッドはアレルギーの回答を最大30秒（環境変数で変更可）待ってから生成する
- 締切までに回答が無ければ、レポートに「アレルギー情報は反映されていません」と明記する

実際の API は呼ばない（レポート生成・インタビュアーのコメントは偽物に差し替える）。
"""
import time

import pytest

NOTICE = "アレルギー情報は反映されていません"


@pytest.fixture()
def captured(monkeypatch):
    """レポート生成を偽物にし、渡された conditions を記録する"""
    import app.routes.report as report_module
    import interviewer_engine

    calls = []

    def _fake_report(rag_context, conditions):
        calls.append(dict(conditions))
        yield "data: シェフのおすすめはクレソンのおひたしです\n\n"

    monkeypatch.setattr(report_module, "generate_multi_persona_report", _fake_report)
    monkeypatch.setattr(interviewer_engine, "generate_interviewer_response",
                        lambda *args, **kwargs: "なるほど！")
    monkeypatch.setenv("ALLERGY_POLL_INTERVAL", "0.01")
    return calls


def _new_client():
    from app import app as flask_app

    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = flask_app.test_client()
    client.get("/")  # session_id を作る
    return client


def _start_report(client, conditions=None):
    with client.session_transaction() as sess:
        sess["pending_report"] = {"rag_context": "", "conditions": conditions or {"genre": "和食"}}
    assert client.post("/start_report").status_code == 200
    # 画面と同じく、最初は空の回答でインタビューを始める
    first = client.post("/interviewer", json={"answer": "", "last_question_id": ""}).get_json()
    assert first["status"] == "interviewing"
    assert first["next_question_id"] == "allergy"  # アレルギーが1問目
    return first


def _answer_allergy(client, answer):
    return client.post("/interviewer", json={"answer": answer, "last_question_id": "allergy"})


def _wait_done(client, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get("/report_status").get_json()
        if data["status"] in ("done", "failed"):
            return data
        time.sleep(0.02)
    raise AssertionError("レポートが締切内に完成しませんでした")


def _sid(client):
    with client.session_transaction() as sess:
        return sess["session_id"]


# ---------------------------------------------------------------------------
# 1〜3：締切つきで待つ（案A）
# ---------------------------------------------------------------------------

def test_allergy_answered_before_deadline_is_reflected(captured, monkeypatch):
    """1. AC4：締切内に「卵」と答えると、レポート生成の条件に入り、注記は付かない"""
    monkeypatch.setenv("ALLERGY_WAIT_SECONDS", "5")
    client = _new_client()
    _start_report(client)
    _answer_allergy(client, "卵")

    data = _wait_done(client)
    assert data["status"] == "done"
    assert captured[-1]["allergy"] == "卵"
    assert NOTICE not in data["report"]


def test_answer_none_starts_generation_immediately(captured, monkeypatch):
    """2. 「なし」と答えたら、締切を待たずにすぐ生成し、食材の制約は付けない"""
    monkeypatch.setenv("ALLERGY_WAIT_SECONDS", "30")
    client = _new_client()
    _start_report(client)
    started = time.time()
    _answer_allergy(client, "なし")

    data = _wait_done(client, timeout=3.0)
    assert time.time() - started < 3.0  # 30秒の締切を待っていない
    assert data["status"] == "done"
    assert not captured[-1].get("allergy")
    assert NOTICE not in data["report"]


def test_no_answer_by_deadline_adds_notice(captured, monkeypatch):
    """3. 締切までに回答が無ければ、制約なしで生成し、レポートに未反映の注記を付ける（UC3 2b）"""
    monkeypatch.setenv("ALLERGY_WAIT_SECONDS", "0.2")
    client = _new_client()
    _start_report(client)

    data = _wait_done(client)
    assert data["status"] == "done"
    assert not captured[-1].get("allergy")
    assert data["report"].startswith(NOTICE)


# ---------------------------------------------------------------------------
# 4〜5：保存先はサーバー側（session ではない）
# ---------------------------------------------------------------------------

def test_generation_reads_server_side_store_not_session(captured, monkeypatch):
    """4. 生成側は session ではなく report_cache を読む（Flask のリクエストの外でも回答が見える）"""
    from app.cache import report_cache
    from app.routes.report import wait_for_allergy

    monkeypatch.setenv("ALLERGY_POLL_INTERVAL", "0.01")
    report_cache.set("sid-server-side", {"status": "generating", "interview": {"allergy": "卵"}})
    interview, answered = wait_for_allergy("sid-server-side", timeout=1.0)
    assert answered is True
    assert interview["allergy"] == "卵"

    # /interviewer は回答を session に書かない
    client = _new_client()
    with client.session_transaction() as sess:
        sess["pending_report"] = {"rag_context": "", "conditions": {}}
    monkeypatch.setenv("ALLERGY_WAIT_SECONDS", "5")
    client.post("/start_report")
    client.post("/interviewer", json={"answer": "", "last_question_id": ""})
    _answer_allergy(client, "えび")
    with client.session_transaction() as sess:
        assert "interview_conditions" not in sess
    assert report_cache.get(_sid(client))["interview"]["allergy"] == "えび"
    _wait_done(client)


def test_interview_answers_are_separated_by_session(captured, monkeypatch):
    """5. INV_18：インタビューの回答は session_id ごとに分かれて保存される"""
    from app.cache import report_cache

    monkeypatch.setenv("ALLERGY_WAIT_SECONDS", "5")
    client_a, client_b = _new_client(), _new_client()
    _start_report(client_a)
    _start_report(client_b)
    _answer_allergy(client_a, "卵")
    _answer_allergy(client_b, "そば")

    sid_a, sid_b = _sid(client_a), _sid(client_b)
    assert sid_a != sid_b
    # 完成後も /report_status で取り出すまでは、それぞれの保存先に自分の回答だけが残っている
    assert report_cache.get(sid_a)["interview"]["allergy"] == "卵"
    assert report_cache.get(sid_b)["interview"]["allergy"] == "そば"
    _wait_done(client_a)
    _wait_done(client_b)
    allergies = sorted(c.get("allergy") for c in captured[-2:])
    assert allergies == ["そば", "卵"]


# ---------------------------------------------------------------------------
# 6〜7：ペルソナのプロンプト（persona_engine.py）
# ---------------------------------------------------------------------------

def test_persona_prompt_contains_original_question():
    """6. ペルソナに渡す文脈に、お客さんの最初の質問（T6 の original_question）が入る"""
    from persona_engine import build_persona_context

    context = build_persona_context("参考データ", {"original_question": "すき焼きで余ったクレソンどうしよう"})
    assert "すき焼きで余ったクレソンどうしよう" in context


def test_persona_prompt_tells_to_avoid_allergen():
    """7. アレルギーの食材を「使わない」ようにペルソナへ指示する（シェフ・栄養士の両方に同じ文脈が渡る）"""
    from persona_engine import build_persona_context

    context = build_persona_context("参考データ", {"allergy": "卵"})
    assert "次の食材は使わないこと：卵" in context

    no_constraint = build_persona_context("参考データ", {})
    assert "使わないこと" not in no_constraint
