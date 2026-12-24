"""
Tool Selector：お客さんの質問を TYPE_0／TYPE_1／TYPE_3 のどれか1つに分類する。

- TYPE_0：挨拶・定番の質問 → 定型文を返す（LLMもRAGも使わない：INV_8）
- TYPE_1：地域・季節・用途のキーワード → 該当する料理を一覧で返す
- TYPE_3：上のどちらでもない質問 → 対話で条件を集めてレポートへ（INV_9・INV_11）
  ※ TYPE_2 は廃止し TYPE_3 に統合済み（INV_14）

分類の方法（T3 / #23 で変更）：
  以前は spaCy（日本語の形態素解析）で質問を単語に分けてから辞書と照合していた。
  辞書のキーワードは短い単語だけなので、「質問文の中にキーワードが含まれるか」
  （部分一致）で十分に判定できる。spaCy をやめることで、起動時に読み込んでいた
  大きな辞書データがメモリから消え、依存パッケージも減る。

  一致の優先順位：
    1. TYPE_0 のキーワードが含まれれば TYPE_0（TYPE_1 より優先：INV_7 の排他性）
    2. 次に TYPE_1 のキーワード
    3. どちらも無ければ TYPE_3
  同じ段階で複数のキーワードが含まれるときは、長いキーワードを優先する
  （「南インドのカレー」→「インド」ではなく「南インド」）。同じ長さなら辞書の順番。

辞書（type0_map・type1_map）の形：
  type0_map = {"こんにちは": "応答文", ...}
  type1_map = {"韓国": {"node_type": "Region", "param": "韓国"}, ...}
"""
from typing import Literal

# TYPE_0 で一致するキーワードが無いときの定型文（ガードレール）
DEFAULT_RESPONSE = "クレソンの使い方についてお気軽にどうぞ😊"


def _find_longest_match(question: str, keyword_map: dict) -> str | None:
    """
    質問文に含まれるキーワードのうち、いちばん長いものを返す（無ければ None）。
    長さが同じなら、辞書に先に登録されたものを返す。
    """
    best = None
    for keyword in keyword_map:  # dict は登録順を保つ
        if keyword and keyword in question:
            if best is None or len(keyword) > len(best):
                best = keyword
    return best


def classify(
    question: str,
    type0_map: dict,
    type1_map: dict,
) -> Literal["TYPE_0", "TYPE_1", "TYPE_3"]:
    """
    INV_7：排他的に1つの Type を返す
    INV_8：TYPE_0 には RAG を適用しない（呼び出し側で定型文を返す）
    INV_9・INV_11：キーワードが無い質問は TYPE_3 へフォールバックする
    INV_14：TYPE_2 は返さない
    """
    if _find_longest_match(question, type0_map) is not None:
        return "TYPE_0"
    if _find_longest_match(question, type1_map) is not None:
        return "TYPE_1"
    return "TYPE_3"


def get_type0_response(question: str, type0_map: dict) -> str:
    """TYPE_0 の定型文を返す。一致が無ければガードレールの定型文"""
    keyword = _find_longest_match(question, type0_map)
    if keyword is None:
        return DEFAULT_RESPONSE
    return type0_map[keyword]


def match_type1(question: str, type1_map: dict) -> dict | None:
    """TYPE_1 で一致したパターン {"node_type": ..., "param": ...} を返す（無ければ None）"""
    keyword = _find_longest_match(question, type1_map)
    if keyword is None:
        return None
    return type1_map[keyword]
