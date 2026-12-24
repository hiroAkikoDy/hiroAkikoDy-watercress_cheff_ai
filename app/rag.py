"""
RAG の部品をまとめるモジュール（T5 / #25 で Neo4jVector からスナップショットへ切り替え）。

【バグ①の教訓：部品は「関数経由」で取る】
以前の chat.py は `from app.rag import retriever` と書いていた。
Python の from-import は、import した瞬間の値（このときは None）を写し取るだけなので、
あとで初期化しても chat.py 側は None のまま → /chat が常に500 になっていた。
そこで、外から部品を使うときは必ず get_retriever()・get_chain()・get_tool_maps() を呼ぶ。

【外部DBにはつながない（INV_19）】
データは data/snapshot.json を起動時に1回だけ読む（app/snapshot.py の get_snapshot）。
接続が切れることがないので、keepalive（旧 INV_5）も不要になった。
"""
import logging
import os
import threading

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnablePassthrough
from langchain_openai import ChatOpenAI

from app.snapshot import SnapshotRetriever, build_retriever, get_snapshot

logger = logging.getLogger(__name__)

LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "120"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "4096"))  # INV_1：2048以上
MODEL_NAME = os.getenv("LLM_MODEL", "GLM-4.7-Flash")
TYPE1_LIMIT = 3  # TYPE_1 で紹介する料理の件数（旧 Cypher の LIMIT 3 と同じ）

SYSTEM_PROMPT_TEMPLATE = """あなたは「ナナカファームのクレソン料理アドバイザー」です。
熊本の清らかな水で育てたクレソンを手に取ったあなたに、
今夜の食卓で使いこなせるレシピをご提案します。

【得意なこと】
・家庭で作れる具体的なレシピと調理のポイント
・冷蔵庫にある食材とクレソンの組み合わせ提案
・余ったクレソンの翌日活用法
・クレソンの栄養・保存方法のアドバイス
・世界19ジャンル190品超のクレソン料理の知識

【回答スタイル】
・家庭料理レベルでわかりやすく説明する
・材料は身近なスーパーで手に入るものを使う
・クレソン料理に関係ない質問には
  「クレソンの使い方についてお気軽にどうぞ😊」と答える

【参考データ】
{context}

質問: {question}

回答:"""

# 部品はプロセスで1つだけ作る（INV_4：workers=1 なので、プロセス内で共有すればよい）
_lock = threading.Lock()
_retriever: SnapshotRetriever | None = None
_chain = None


def format_docs(docs) -> str:
    """検索結果を、LLM に渡す【参考データ】の文章にする"""
    formatted = []
    for i, doc in enumerate(docs, 1):
        formatted.append(f"{i}. {doc.page_content}")
        formatted.append(f"   - 地域: {doc.metadata.get('region', '不明')}")
        formatted.append(f"   - 季節: {doc.metadata.get('season', '不明')}")
        formatted.append(f"   - 用途: {doc.metadata.get('use_case', '不明')}")
    return "\n".join(formatted)


def _build_llm() -> ChatOpenAI:
    """Z.ai の GLM を OpenAI 互換の口で使う（キーは環境変数から：INV_3）"""
    return ChatOpenAI(
        model=MODEL_NAME,
        openai_api_key=os.getenv("ZAI_API_KEY"),
        openai_api_base="https://api.z.ai/api/paas/v4/",
        temperature=0.7,
        timeout=LLM_TIMEOUT,
        max_tokens=LLM_MAX_TOKENS,
    )


def get_retriever() -> SnapshotRetriever:
    """ハイブリッド検索の部品を返す（初回だけ作る）"""
    global _retriever
    if _retriever is None:
        with _lock:
            if _retriever is None:
                _retriever = build_retriever()
    return _retriever


def get_chain():
    """RAG チェーン（検索 → 参考データ → プロンプト → LLM → 文字列）を返す（初回だけ作る）"""
    global _chain
    if _chain is None:
        retriever = get_retriever()
        with _lock:
            if _chain is None:
                prompt = ChatPromptTemplate.from_template(SYSTEM_PROMPT_TEMPLATE)
                _chain = (
                    {"context": retriever | format_docs, "question": RunnablePassthrough()}
                    | prompt
                    | _build_llm()
                    | StrOutputParser()
                )
    return _chain


def get_tool_maps() -> tuple[dict, dict]:
    """Tool Selector の辞書（TYPE_0・TYPE_1）を返す。辞書はスナップショットに入っている（INV_10）"""
    snapshot = get_snapshot()
    return snapshot.type0_map, snapshot.type1_map


# TYPE_1 の node_type と、料理データのどの項目で絞り込むかの対応
_TYPE1_FIELDS = {"Region": "region", "season": "season", "use_case": "use_case"}


def find_type1_dishes(pattern: dict, limit: int = TYPE1_LIMIT) -> list[str]:
    """
    TYPE_1 のパターンに合う料理の本文を、料理の並び順（id順）で最大 limit 件返す。

    旧方式（Cypher）は地域だけ完全一致（c.region = $param）だったため、
    料理データの「フランス料理」と辞書の「フランス」が一致せず、常に0件だった。
    ここでは地域も季節・用途と同じく部分一致にする。
    """
    field_name = _TYPE1_FIELDS.get(pattern.get("node_type", ""))
    param = pattern.get("param") or ""
    if field_name is None or not param:
        return []
    texts = []
    for chunk in get_snapshot().chunks:
        if param in str(chunk.metadata.get(field_name, "")):
            texts.append(chunk.text)
            if len(texts) >= limit:
                break
    return texts


def format_type1_response(param: str, texts: list[str]) -> str:
    """TYPE_1 の応答文（旧 get_type1_response と同じ形）"""
    lines = [f"「{param}」に関するクレソン料理をご紹介します🌿\n"]
    for i, text in enumerate(texts, 1):
        lines.append(f"{i}. {text}")
    return "\n".join(lines)


def initialize() -> None:
    """
    起動時に1回呼ぶ。スナップショットを読み込み、検索部品とチェーンを作る。
    スナップショットが壊れていれば SnapshotError で起動を止める（fail fast：design.md §1.3）。
    """
    snapshot = get_snapshot()
    get_chain()
    type0_map, type1_map = get_tool_maps()
    logger.info(
        "RAG初期化完了（料理 %d件、TYPE_0 %d語、TYPE_1 %d語）",
        len(snapshot.chunks), len(type0_map), len(type1_map),
    )


def reset_for_tests() -> None:
    """テスト専用：作った部品を捨てる（スナップショット自体は snapshot.reset_snapshot_for_tests で）"""
    global _retriever, _chain
    with _lock:
        _retriever = None
        _chain = None
