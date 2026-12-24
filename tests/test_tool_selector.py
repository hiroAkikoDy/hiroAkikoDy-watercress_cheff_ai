"""
T3（#23）：Tool Selector から spaCy を外し、辞書キーワードの部分一致で分類するテスト。

対応する不変条件：
  INV_7  排他的に1つの Type に分類する
  INV_9・INV_11  キーワードが無い質問は TYPE_3（対話）に落とす
  INV_14 TYPE_2 は廃止し TYPE_3 に統合する
"""
import subprocess
import sys
from pathlib import Path

from tool_selector import classify, get_type0_response, match_type1

REPO_ROOT = Path(__file__).resolve().parent.parent

# 本番の辞書（data/source/dictionary.json）と同じ形の、テスト用の小さな辞書
TYPE0_MAP = {
    "こんにちは": "こんにちは！ナナカファームのクレソン料理AIです🌿",
    "ありがとう": "お役に立てて嬉しいです🌿",
}
TYPE1_MAP = {
    "韓国": {"node_type": "Region", "param": "韓国"},
    "鍋": {"node_type": "use_case", "param": "鍋料理"},
    "すき焼き": {"node_type": "use_case", "param": "鍋料理"},
    "インド": {"node_type": "Region", "param": "インド"},
    "南インド": {"node_type": "Region", "param": "南インド"},
}


def test_greeting_is_type0():
    """1. 「こんにちは」→ TYPE_0"""
    assert classify("こんにちは", TYPE0_MAP, TYPE1_MAP) == "TYPE_0"


def test_korean_is_type1_with_region():
    """2. 「韓国料理でクレソン」→ TYPE_1、地域パターンが取れる"""
    question = "韓国料理でクレソン"
    assert classify(question, TYPE0_MAP, TYPE1_MAP) == "TYPE_1"
    assert match_type1(question, TYPE1_MAP) == {"node_type": "Region", "param": "韓国"}


def test_no_keyword_is_type3():
    """3. 「今夜どうしよう」→ TYPE_3"""
    assert classify("今夜どうしよう", TYPE0_MAP, TYPE1_MAP) == "TYPE_3"


def test_type0_wins_over_type1():
    """4. 「こんにちは、鍋に使いたい」→ TYPE_0（TYPE_0 が優先：INV_7 の排他性）"""
    assert classify("こんにちは、鍋に使いたい", TYPE0_MAP, TYPE1_MAP) == "TYPE_0"


def test_longest_keyword_wins():
    """5. 「南インドのカレー」→ 長い「南インド」が「インド」より優先される"""
    assert match_type1("南インドのカレー", TYPE1_MAP) == {"node_type": "Region", "param": "南インド"}


def test_type2_never_returned():
    """6. 戻り値に "TYPE_2" が絶対に出ない（INV_14）"""
    questions = ["", "クレソン", "こんにちは", "韓国", "すき焼きで余ったクレソンどうしよう", "？？？"]
    for q in questions:
        result = classify(q, TYPE0_MAP, TYPE1_MAP)
        assert result in ("TYPE_0", "TYPE_1", "TYPE_3")
        assert result != "TYPE_2"


def test_type0_response_default_when_no_match():
    """7. get_type0_response が該当なしのとき既定の定型文を返す"""
    assert get_type0_response("今夜どうしよう", TYPE0_MAP) == "クレソンの使い方についてお気軽にどうぞ😊"


def test_import_does_not_load_spacy():
    """
    8. tool_selector を import しても spacy が読み込まれない。

    同じプロセスでは、他のテストやライブラリが spacy を読み込んでいる可能性があるため、
    新しい Python プロセスで tool_selector だけを import して確かめる。
    """
    code = "import sys, tool_selector; print('spacy' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == "False"
