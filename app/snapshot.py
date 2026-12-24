"""
スナップショット方式の検索部品（specs/design.md §1.2〜1.4）。

これまでは料理データを外部の Neo4j Aura に置き、質問のたびに問い合わせていた。
Aura のDBが削除されて本番が止まった（2026-12 インシデント）ため、料理データを
1つのファイル（data/snapshot.json）にまとめてアプリに同梱し、起動時に1回だけ
メモリへ読み込む方式に変えた。外部DBへの接続・keepalive・再接続処理はもう要らない。

このモジュールの部品：
  - SnapshotData      … 読み込んで検証済みの料理一覧・ベクトル・辞書
  - get_snapshot()    … プロセスで1回だけ読み込む入口（スレッドロック付き）
  - QueryEmbedder     … 質問文をベクトルにする。失敗したら None を返して検索を止めない
  - SnapshotRetriever … LangChain の BaseRetriever。ベクトル検索とキーワード検索の点数を
                        それぞれ最大値で正規化し、大きいほうを採って上位 k 件を返す
                        （旧 Neo4jVector のハイブリッド検索と同じ合成方法）

合成方法の経緯（design.md 変更履歴 2026-12-24）：
  当初は RRF（順位融合）を使ったが、実データで「すき焼き」の料理がベクトル46位のため
  キーワードで上位でも出てこなかった。旧 Neo4jVector は「正規化スコアの最大値」で合成して
  おり、キーワードだけで強く一致する料理も上位に残る。判例（WORK_REPORT_20260503_1643）に
  合わせてこちらに戻した。

なぜ numpy を使わないか：
  190件 × 1536次元の内積は約29万回の掛け算で、標準ライブラリだけでも数十ミリ秒で終わる。
  新しい依存パッケージを増やさない方針（design.md §0）を優先した。
"""
import base64
import json
import logging
import math
import operator
import os
import sys
import threading
import unicodedata
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT_PATH = REPO_ROOT / "data" / "snapshot.json"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_MIN_CHUNKS = 190


class SnapshotError(Exception):
    """スナップショットが壊れている・前提と合わないときの例外（起動を止める）"""


# ---------------------------------------------------------------------------
# ベクトルの保存形式（float32 を base64 文字列に）
# ---------------------------------------------------------------------------

def _normalize(values) -> list[float]:
    """長さ1に正規化する。正規化しておくと、コサイン類似度＝内積で計算できる"""
    norm = sum(v * v for v in values) ** 0.5
    if norm == 0:
        return [0.0 for _ in values]
    return [v / norm for v in values]


def encode_vector(values) -> str:
    """ベクトルを正規化して float32（リトルエンディアン）の base64 文字列にする"""
    arr = array("f", _normalize(values))
    if sys.byteorder == "big":
        arr.byteswap()
    return base64.b64encode(arr.tobytes()).decode("ascii")


def decode_vector(text: str) -> array:
    """encode_vector の逆。float32 の配列に戻す"""
    arr = array("f")
    arr.frombytes(base64.b64decode(text))
    if sys.byteorder == "big":
        arr.byteswap()
    return arr


# ---------------------------------------------------------------------------
# キーワード検索（日本語の文字2-gram）
# ---------------------------------------------------------------------------

def char_bigrams(text: str) -> set[str]:
    """
    文字2-gram の集合。「すき焼き」→ {"すき", "き焼", "焼き"}。
    形態素解析の辞書なしで、日本語の部分一致に強い。
    全角・半角のゆれは NFKC で、英字の大小は小文字化でそろえる。空白は無視する。
    """
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = "".join(ch for ch in normalized if not ch.isspace())
    if len(normalized) < 2:
        return {normalized} if normalized else set()
    return {normalized[i:i + 2] for i in range(len(normalized) - 1)}


# ---------------------------------------------------------------------------
# スナップショットのデータ
# ---------------------------------------------------------------------------

@dataclass
class SnapshotChunk:
    id: str
    text: str
    metadata: dict
    vector: array
    bigrams: set[str] = field(default_factory=set)


@dataclass
class SnapshotData:
    embedding_model: str
    dim: int
    chunks: list[SnapshotChunk]
    dictionary: dict
    created_at: str = ""
    # 2-gram ごとの IDF（その2-gramを含む料理が少ないほど大きい）。読み込み時に1回だけ計算する
    idf: dict = field(default_factory=dict)

    @property
    def type0_map(self) -> dict:
        """Tool Selector 用：{キーワード: 応答文}（INV_10：辞書はデータで管理）"""
        return {kw: entry["response"]
                for entry in self.dictionary.get("type0", []) for kw in entry["keywords"]}

    @property
    def type1_map(self) -> dict:
        """Tool Selector 用：{キーワード: {"node_type", "param"}}"""
        return {kw: {"node_type": entry["node_type"], "param": entry["param"]}
                for entry in self.dictionary.get("type1", []) for kw in entry["keywords"]}


def load_snapshot_dict(raw: dict, expected_model: str, min_chunks: int = DEFAULT_MIN_CHUNKS) -> SnapshotData:
    """
    JSON から読んだ辞書を検証して SnapshotData にする。
    1つでも前提と違えば SnapshotError（壊れたデータで黙って動かない：fail fast）。
    """
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise SnapshotError(f"schema_version が {SCHEMA_VERSION} ではありません：{raw.get('schema_version')}")

    model = raw.get("embedding_model")
    if model != expected_model:
        raise SnapshotError(
            f"embedding_model が一致しません（スナップショット：{model}、実行時の設定：{expected_model}）。"
            "質問と料理を同じモデルでベクトル化しないと検索が成り立ちません"
        )

    dim = raw.get("dim")
    if not isinstance(dim, int) or dim <= 0:
        raise SnapshotError(f"dim が不正です：{dim}")

    chunks = []
    for item in raw.get("chunks", []):
        vector = decode_vector(item["vector_b64"])
        if len(vector) != dim:
            raise SnapshotError(f"ベクトルの長さが dim と一致しません：{item.get('id')}（{len(vector)} ≠ {dim}）")
        chunks.append(SnapshotChunk(
            id=item["id"],
            text=item["text"],
            metadata=dict(item.get("metadata", {})),
            vector=vector,
            bigrams=char_bigrams(item["text"]),
        ))

    if len(chunks) < min_chunks:
        raise SnapshotError(f"料理の件数が足りません：{len(chunks)}件（最低 {min_chunks}件）")

    stats = raw.get("stats", {})
    if stats.get("chunk_count") != len(chunks):
        raise SnapshotError(f"stats.chunk_count（{stats.get('chunk_count')}）と実際の件数（{len(chunks)}）が違います")

    dictionary = raw.get("dictionary", {})
    for key in ("type0", "type1"):
        if not isinstance(dictionary.get(key), list):
            raise SnapshotError(f"dictionary.{key} がありません")

    return SnapshotData(
        embedding_model=model,
        dim=dim,
        chunks=chunks,
        dictionary=dictionary,
        created_at=raw.get("created_at", ""),
        idf=_compute_idf(chunks),
    )


def _compute_idf(chunks: list[SnapshotChunk]) -> dict:
    """
    IDF = log((料理の数 + 1) / (その2-gramを含む料理の数 + 1))
    全部の料理に含まれる2-gram（「クレソン」の クレ・レソ・ソン など）は 0 になり、点数に効かない。
    """
    total = len(chunks)
    document_frequency: dict = {}
    for chunk in chunks:
        for gram in chunk.bigrams:
            document_frequency[gram] = document_frequency.get(gram, 0) + 1
    return {gram: math.log((total + 1) / (df + 1)) for gram, df in document_frequency.items()}


# ---------------------------------------------------------------------------
# プロセスで1回だけ読み込む（AC8：何度呼んでも読み込みは1回）
# ---------------------------------------------------------------------------

_snapshot: SnapshotData | None = None
_load_count = 0
_lock = threading.Lock()


def embedding_model_name() -> str:
    return os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)


def get_snapshot() -> SnapshotData:
    """スナップショットを返す。初回だけファイルを読み、以後は同じものを返す"""
    global _snapshot, _load_count
    if _snapshot is not None:
        return _snapshot
    with _lock:
        if _snapshot is None:  # ロック待ちの間に他のスレッドが読み終えていないか再確認
            path = Path(os.getenv("SNAPSHOT_PATH", str(DEFAULT_SNAPSHOT_PATH)))
            min_chunks = int(os.getenv("SNAPSHOT_MIN_CHUNKS", str(DEFAULT_MIN_CHUNKS)))
            if not path.exists():
                raise SnapshotError(f"スナップショットがありません：{path}（scripts/build_snapshot.py で作成）")
            raw = json.loads(path.read_text(encoding="utf-8"))
            _snapshot = load_snapshot_dict(raw, expected_model=embedding_model_name(), min_chunks=min_chunks)
            _load_count += 1
            logger.info("スナップショット読み込み完了：%d件（%s）", len(_snapshot.chunks), path.name)
    return _snapshot


def snapshot_load_count() -> int:
    return _load_count


def reset_snapshot_for_tests() -> None:
    """テスト専用：読み込み済みの状態を捨てる"""
    global _snapshot, _load_count
    with _lock:
        _snapshot = None
        _load_count = 0


# ---------------------------------------------------------------------------
# 質問文のベクトル化（失敗しても検索は止めない：G4.2）
# ---------------------------------------------------------------------------

class QueryEmbedder:
    """
    質問文をベクトルにする。embed_query を持つ部品（OpenAIEmbeddings など）を包む。
    失敗したら None を返し、呼び出し側はキーワード検索だけで続ける。
    部品を渡さなければ、初回に OpenAIEmbeddings を1回だけ作る（遅延生成）。
    """

    def __init__(self, backend: Any = None):
        self._backend = backend
        self._lock = threading.Lock()

    def _get_backend(self):
        if self._backend is None:
            with self._lock:
                if self._backend is None:
                    from langchain_openai import OpenAIEmbeddings
                    self._backend = OpenAIEmbeddings(
                        model=embedding_model_name(),
                        timeout=float(os.getenv("EMBEDDING_TIMEOUT", "10")),
                        max_retries=int(os.getenv("EMBEDDING_MAX_RETRIES", "1")),
                    )
        return self._backend

    def embed(self, text: str) -> list[float] | None:
        try:
            return _normalize(self._get_backend().embed_query(text))
        except Exception as e:  # noqa: BLE001  障害の種類を問わずキーワード検索へ切り替える
            logger.warning("質問のベクトル化に失敗したため、キーワード検索だけで続けます：%s", type(e).__name__)
            return None


# ---------------------------------------------------------------------------
# 検索
# ---------------------------------------------------------------------------

def vector_scores(query_vector: list[float], data: SnapshotData) -> list[float]:
    """各料理とのコサイン類似度（保存時に正規化済みなので内積）"""
    if len(query_vector) != data.dim:
        logger.warning("質問ベクトルの次元（%d）がスナップショット（%d）と違うため使いません",
                       len(query_vector), data.dim)
        return []
    mul = operator.mul
    return [sum(map(mul, query_vector, chunk.vector)) for chunk in data.chunks]


def keyword_scores(query: str, data: SnapshotData) -> list[float]:
    """
    各料理のキーワード点数（0〜1）＝ 料理の本文に含まれる質問の2-gramの IDF の合計 ÷ 質問の2-gramの IDF の合計。
    どの料理にもある語（「クレソン」）は IDF が 0 なので点数に効かず、
    「すき焼き」のように少数の料理にしかない語が強く効く。
    """
    query_grams = char_bigrams(query)
    weights = {gram: data.idf.get(gram, 0.0) for gram in query_grams}
    total = sum(weights.values())
    if total == 0:
        return [0.0 for _ in data.chunks]
    return [sum(w for gram, w in weights.items() if gram in chunk.bigrams) / total
            for chunk in data.chunks]


def _scale_by_max(scores: list[float]) -> list[float]:
    """最大値で割って 0〜1 にそろえる（最大値が0以下なら全部0）"""
    if not scores:
        return []
    top = max(scores)
    if top <= 0:
        return [0.0 for _ in scores]
    return [max(s, 0.0) / top for s in scores]


def fuse_scores(vector: list[float], keyword: list[float]) -> list[float]:
    """
    ハイブリッドの点数＝ max(ベクトル点数 ÷ その最大値, キーワード点数 ÷ その最大値)。
    旧 Neo4jVector の hybrid 検索と同じ考え方で、どちらか一方で1位なら最高点になる。
    ベクトルが使えないとき（空のリスト）は、キーワードだけで決まる。
    """
    scaled_keyword = _scale_by_max(keyword)
    scaled_vector = _scale_by_max(vector) if vector else [0.0 for _ in keyword]
    return [max(v, k) for v, k in zip(scaled_vector, scaled_keyword)]


class SnapshotRetriever(BaseRetriever):
    """
    LangChain の BaseRetriever 互換のハイブリッド検索。
    将来 SQLite などへ差し替えるときも、この部品を交換するだけで済む（design.md §0）。
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    data: Any
    embedder: Any
    k: int = 3

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun | None = None
    ) -> list[Document]:
        data: SnapshotData = self.data

        # ベクトル（失敗したら空のまま＝キーワードだけで続ける：G4.2）
        query_vector = self.embedder.embed(query)
        v_scores = vector_scores(query_vector, data) if query_vector is not None else []

        # キーワード（IDF で重みづけした文字2-gram）
        k_scores = keyword_scores(query, data)

        fused = fuse_scores(v_scores, k_scores)
        if not any(score > 0 for score in fused):
            return []  # どちらの方法でも手がかりが無い

        # 点数の高い順。同点なら料理の並び順（id順）で安定させる
        top = sorted(range(len(fused)), key=lambda i: (-fused[i], i))[: self.k]
        documents = []
        for i in top:
            chunk = data.chunks[i]
            metadata = {**chunk.metadata, "id": chunk.id}
            documents.append(Document(page_content=chunk.text, metadata=metadata))
        return documents


def build_retriever(k: int | None = None, embedder: QueryEmbedder | None = None) -> SnapshotRetriever:
    """本番用の Retriever を作る（スナップショットは get_snapshot で1回だけ読む）"""
    return SnapshotRetriever(
        data=get_snapshot(),
        embedder=embedder or QueryEmbedder(),
        k=k or int(os.getenv("RETRIEVER_K", "3")),
    )


# 型チェック用の別名（埋め込み関数の型）
EmbedDocuments = Callable[[list[str]], list[list[float]]]
