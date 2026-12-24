"""
T2（#22）：スナップショット中核（SnapshotStore・SnapshotRetriever・QueryEmbedder）のテスト。

本物の OpenAI は呼ばない。ベクトルは小さな次元の固定値で作る。
対応：requirements.md AC1（形式の検証）・AC2（Embedding障害時はキーワード検索）・AC8（読み込みは1回）
"""
import json
import random
import time

import pytest
from langchain_core.documents import Document

from app import snapshot as snap
from app.snapshot import (
    QueryEmbedder,
    SnapshotError,
    SnapshotRetriever,
    char_bigrams,
    encode_vector,
    fuse_scores,
    keyword_scores,
    load_snapshot_dict,
)

MODEL = "test-embedding-model"


def _chunk(cid, text, vector, region="熊本"):
    return {
        "id": cid,
        "text": text,
        "metadata": {"dish_name": text[:10], "region": region, "genre": "鍋料理",
                     "section": "テスト", "season": "通年", "use_case": "鍋料理"},
        "vector_b64": encode_vector(vector),
    }


def _snapshot_dict(chunks, dim=3, model=MODEL, schema_version=1):
    return {
        "schema_version": schema_version,
        "created_at": "2026-12-24T00:00:00+09:00",
        "embedding_model": model,
        "dim": dim,
        "source_sha256": "dummy",
        "chunks": chunks,
        "dictionary": {
            "type0": [{"pattern_id": "greeting", "keywords": ["こんにちは"], "response": "こんにちは🌿"}],
            "type1": [{"pattern_id": "use_nabe", "node_type": "use_case", "param": "鍋料理",
                       "keywords": ["鍋", "すき焼き"]}],
        },
        "stats": {"chunk_count": len(chunks), "type0_count": 1, "type1_count": 1},
    }


def _three_chunks():
    return [
        _chunk("dish-0001", "クレソンのすき焼き（熊本）甘辛い割り下でさっと煮る", [1.0, 0.0, 0.0]),
        _chunk("dish-0002", "クレソンサラダ（フランス）レモンで和える", [0.0, 1.0, 0.0], region="フランス"),
        _chunk("dish-0003", "クレソンのスープ（ベトナム）鶏だしで煮る", [0.0, 0.0, 1.0], region="ベトナム"),
    ]


class FixedEmbedder:
    """決まったベクトルを返すテスト用の Embedding"""

    def __init__(self, vector):
        self.vector = vector

    def embed_query(self, text):
        return self.vector


class FailingEmbedder:
    """必ず失敗するテスト用の Embedding（OpenAI 障害の代わり）"""

    def embed_query(self, text):
        raise ConnectionError("embedding API is down")


# ---------------------------------------------------------------------------
# 1〜4. 読み込み時の検証（壊れたスナップショットでは起動しない：fail fast）
# ---------------------------------------------------------------------------

def test_rejects_unknown_schema_version():
    with pytest.raises(SnapshotError, match="schema_version"):
        load_snapshot_dict(_snapshot_dict(_three_chunks(), schema_version=99),
                           expected_model=MODEL, min_chunks=3)


def test_rejects_vector_length_mismatch():
    chunks = _three_chunks()
    chunks[1]["vector_b64"] = encode_vector([0.0, 1.0])  # dim=3 なのに2次元
    with pytest.raises(SnapshotError, match="dim"):
        load_snapshot_dict(_snapshot_dict(chunks), expected_model=MODEL, min_chunks=3)


def test_rejects_too_few_chunks():
    with pytest.raises(SnapshotError, match="件数"):
        load_snapshot_dict(_snapshot_dict(_three_chunks()), expected_model=MODEL, min_chunks=190)


def test_rejects_embedding_model_mismatch():
    with pytest.raises(SnapshotError, match="embedding_model"):
        load_snapshot_dict(_snapshot_dict(_three_chunks()),
                           expected_model="another-model", min_chunks=3)


# ---------------------------------------------------------------------------
# 5. 読み込みはプロセスで1回だけ（AC8・Avoid[メモリ増加]）
# ---------------------------------------------------------------------------

def test_snapshot_is_loaded_only_once(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(_snapshot_dict(_three_chunks()), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("SNAPSHOT_PATH", str(path))
    monkeypatch.setenv("EMBEDDING_MODEL", MODEL)
    monkeypatch.setenv("SNAPSHOT_MIN_CHUNKS", "3")
    snap.reset_snapshot_for_tests()

    first = snap.get_snapshot()
    for _ in range(100):
        assert snap.get_snapshot() is first
    assert snap.snapshot_load_count() == 1
    snap.reset_snapshot_for_tests()


# ---------------------------------------------------------------------------
# 6〜9. 検索の部品
# ---------------------------------------------------------------------------

def test_vector_search_ranks_closest_first():
    """6. ベクトル検索：質問のベクトルにいちばん近い料理が先頭"""
    data = load_snapshot_dict(_snapshot_dict(_three_chunks()), expected_model=MODEL, min_chunks=3)
    # キーワードが一致しない質問文にして、ベクトルの効果だけを見る
    retriever = SnapshotRetriever(data=data, embedder=QueryEmbedder(FixedEmbedder([0.0, 0.9, 0.1])), k=3)
    docs = retriever.invoke("zz")
    assert docs[0].metadata["id"] == "dish-0002"


def test_keyword_scores_match_japanese_bigrams():
    """7. キーワード検索：「すき焼き」を含む料理だけが点数を持つ（形態素解析なしで日本語の部分一致）"""
    assert {"すき", "き焼", "焼き"} <= char_bigrams("すき焼き")
    data = load_snapshot_dict(_snapshot_dict(_three_chunks()), expected_model=MODEL, min_chunks=3)
    scores = keyword_scores("すき焼き", data)
    assert scores[0] > 0          # dish-0001（すき焼き）
    assert scores[1] == 0 and scores[2] == 0


def test_embedding_failure_falls_back_to_keyword_search():
    """8. AC2：Embedding が失敗しても例外を出さず、キーワードの結果を返す"""
    data = load_snapshot_dict(_snapshot_dict(_three_chunks()), expected_model=MODEL, min_chunks=3)
    retriever = SnapshotRetriever(data=data, embedder=QueryEmbedder(FailingEmbedder()), k=3)
    docs = retriever.invoke("すき焼きで余ったクレソン")
    assert docs, "キーワード検索の結果が返るはず"
    assert docs[0].metadata["id"] == "dish-0001"


def test_fusion_uses_max_of_normalized_scores():
    """
    9. 合成：ベクトルとキーワードの点数をそれぞれ最大値で割り、大きいほうを採る
    （旧 Neo4jVector のハイブリッド検索と同じ方式：design.md 変更履歴 2026-12-24）
    """
    vector = [0.9, 0.6, 0.3]     # 最大0.9で割る → 1.0, 0.67, 0.33
    keyword = [0.0, 0.1, 0.5]    # 最大0.5で割る → 0.0, 0.2, 1.0
    fused = fuse_scores(vector, keyword)
    assert fused[0] == 1.0 and fused[2] == 1.0          # どちらかで1位なら最高点
    assert abs(fused[1] - 0.6 / 0.9) < 1e-9
    # キーワードの結果が無いとき（全部0）はベクトルだけで決まる
    assert fuse_scores([0.9, 0.3], [0.0, 0.0]) == [1.0, 0.3 / 0.9]
    # ベクトルが使えないとき（空）はキーワードだけで決まる
    assert fuse_scores([], [0.0, 0.5]) == [0.0, 1.0]


def test_common_bigrams_carry_no_weight():
    """
    9b. IDF：すべての料理に含まれる語（「クレソン」）は、キーワード点数に効かない。
    実データでは190件中187件が「クレソン」を含み、これが雑音になっていた（T4で判明）。
    """
    data = load_snapshot_dict(_snapshot_dict(_three_chunks()), expected_model=MODEL, min_chunks=3)
    assert keyword_scores("クレソン", data) == [0.0, 0.0, 0.0]


def test_keyword_only_match_reaches_top_k():
    """
    9c. ベクトルでは下位でも、キーワードで強く一致する料理は上位k件に入る。
    実データで「すき焼き」の料理がベクトル46位のために出てこなかった問題の再発防止（T4で判明）。
    """
    chunks = [
        _chunk("dish-0001", "クレソンのピザ（イタリア）チーズと焼く", [1.0, 0.0, 0.0]),
        _chunk("dish-0002", "クレソンのパスタ（イタリア）にんにくで炒める", [0.95, 0.05, 0.0]),
        _chunk("dish-0003", "クレソンのキッシュ（フランス）卵で焼く", [0.9, 0.1, 0.0]),
        _chunk("dish-0004", "クレソンのすき焼き（日本）割り下で煮る", [0.0, 0.0, 1.0]),
    ]
    data = load_snapshot_dict(_snapshot_dict(chunks), expected_model=MODEL, min_chunks=4)
    # 質問のベクトルはピザ側に寄っている（ベクトルだけなら すき焼き は最下位）
    retriever = SnapshotRetriever(data=data, embedder=QueryEmbedder(FixedEmbedder([1.0, 0.0, 0.0])), k=3)
    ids = [d.metadata["id"] for d in retriever.invoke("すき焼きで余ったクレソンどうしよう")]
    assert "dish-0004" in ids


# ---------------------------------------------------------------------------
# 10. LangChain の BaseRetriever として使える
# ---------------------------------------------------------------------------

def test_retriever_is_langchain_compatible():
    data = load_snapshot_dict(_snapshot_dict(_three_chunks()), expected_model=MODEL, min_chunks=3)
    retriever = SnapshotRetriever(data=data, embedder=QueryEmbedder(FixedEmbedder([1.0, 0.0, 0.0])), k=2)
    docs = retriever.invoke("クレソンのすき焼き")
    assert len(docs) == 2
    assert all(isinstance(d, Document) for d in docs)
    # 既存の format_docs が使うメタデータがそろっている
    for key in ("region", "season", "use_case"):
        assert key in docs[0].metadata


# ---------------------------------------------------------------------------
# 11. 性能：190件・1536次元で、検索（Embedding呼び出しを除く）が100ms以内
# ---------------------------------------------------------------------------

def test_search_is_fast_enough_for_190_dishes():
    rng = random.Random(0)
    dim = 1536
    chunks = [
        _chunk(f"dish-{i:04d}", f"クレソン料理{i}（地域{i % 19}）説明文です", [rng.uniform(-1, 1) for _ in range(dim)])
        for i in range(1, 191)
    ]
    data = load_snapshot_dict(_snapshot_dict(chunks, dim=dim), expected_model=MODEL, min_chunks=190)
    query_vector = [rng.uniform(-1, 1) for _ in range(dim)]
    retriever = SnapshotRetriever(data=data, embedder=QueryEmbedder(FixedEmbedder(query_vector)), k=3)

    retriever.invoke("すき焼きで余ったクレソン")  # 1回目（ウォームアップ）
    start = time.perf_counter()
    runs = 5
    for _ in range(runs):
        retriever.invoke("すき焼きで余ったクレソン")
    average = (time.perf_counter() - start) / runs
    assert average < 0.1, f"検索が遅すぎる：平均 {average * 1000:.1f}ms"
