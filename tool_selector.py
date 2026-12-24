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


# ---------------------------------------------------------------------------
# 以下の2関数は、Neo4j を使う旧方式との互換のために一時的に残している。
# app/rag.py・app/routes/chat.py がまだ使っているため、スナップショット方式への
# 統合（T5 / #25）で呼び出し元と一緒に削除する（specs/tasks.md 変更履歴 2026-12-24）。
# neo4j パッケージは import しない（driver は呼び出し側から受け取る）。
# ---------------------------------------------------------------------------

def load_keyword_patterns(driver, db_name):
    """【T5で削除予定】Neo4j の ResponseTemplate・QueryPattern から辞書を読む"""
    type0_map = {}
    type1_map = {}
    with driver.session(database=db_name) as session:
        result = session.run("""
            MATCH (r:ResponseTemplate)
            RETURN r.keywords AS keywords, r.response AS response
        """)
        for rec in result:
            for kw in rec["keywords"]:
                type0_map[kw] = rec["response"]
        result = session.run("""
            MATCH (q:QueryPattern)
            RETURN q.keywords AS keywords,
                   q.node_type AS node_type,
                   q.param AS param
        """)
        for rec in result:
            for kw in rec["keywords"]:
                type1_map[kw] = {
                    "node_type": rec["node_type"],
                    "param": rec["param"]
                }
    return type0_map, type1_map


def get_type1_response(question: str, type1_map: dict, driver, db_name: str) -> str | None:
    """【T5で削除予定】TYPE_1 の料理を Neo4j から最大3件探して一覧の文章にする"""
    matched = match_type1(question, type1_map)
    if not matched:
        return None

    node_type = matched["node_type"]
    param = matched["param"]

    with driver.session(database=db_name) as session:
        if node_type == "Region":
            result = session.run("""
                MATCH (c:Chunk)
                WHERE c.region = $param
                RETURN c.text AS text, c.season AS season, c.use_case AS use_case
                LIMIT 3
            """, param=param)
        elif node_type == "season":
            result = session.run("""
                MATCH (c:Chunk)
                WHERE c.season CONTAINS $param
                RETURN c.text AS text, c.region AS region, c.use_case AS use_case
                LIMIT 3
            """, param=param)
        elif node_type == "use_case":
            result = session.run("""
                MATCH (c:Chunk)
                WHERE c.use_case CONTAINS $param
                RETURN c.text AS text, c.region AS region, c.season AS season
                LIMIT 3
            """, param=param)
        else:
            return None

        records = list(result)
        if not records:
            return None

        lines = [f"「{param}」に関するクレソン料理をご紹介します🌿\n"]
        for i, rec in enumerate(records, 1):
            lines.append(f"{i}. {rec['text']}")
        return "\n".join(lines)
