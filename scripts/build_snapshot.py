"""
料理データと辞書から、本番に同梱するスナップショット（data/snapshot.json）を作る。

specs/design.md §1.1 の (2) build。運用者（古閑）がデータを更新したときに1回実行する（UC5）。

  python scripts/build_snapshot.py
    → data/source/dishes.json と data/source/dictionary.json を読み、
      料理の本文を OpenAI Embedding でベクトルにして、1つのファイルに書き出す。

安全のための決まり（G5.1・Avoid[秘密情報の混入]）：
  - 書き出す前に、本番の読み込み処理と同じ検証（app.snapshot.load_snapshot_dict）を通す。
  - API キーのような文字列が含まれていたら書き出さない。
  - いったん一時ファイルに書き、最後に置き換える（途中で失敗しても中途半端なファイルを残さない）。

必要なもの：.env の OPENAI_API_KEY（Embedding 190件で費用はごく少額）
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.snapshot import (  # noqa: E402  # sys.path設定の後に読む
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_MIN_CHUNKS,
    SCHEMA_VERSION,
    EmbedDocuments,
    SnapshotError,
    encode_vector,
    load_snapshot_dict,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DISHES = REPO_ROOT / "data" / "source" / "dishes.json"
DEFAULT_DICTIONARY = REPO_ROOT / "data" / "source" / "dictionary.json"
DEFAULT_OUTPUT = REPO_ROOT / "data" / "snapshot.json"

# スナップショットに入っていてはいけない文字列の例（APIキーなど）
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),          # OpenAI 形式のキー
    re.compile(r"AKIA[0-9A-Z]{16}"),                  # AWS アクセスキー
    re.compile(r"(?i)(api[_-]?key|password|secret)\s*[:=]"),
    re.compile(r"neo4j\+s://[^\s\"]+"),               # 接続先URL
]

METADATA_KEYS = ("dish_name", "region", "genre", "section", "season", "use_case")


class BuildError(Exception):
    """生成に失敗した（書き出さない）"""


def build_snapshot(dishes: list[dict], dictionary: dict, embed_documents: EmbedDocuments,
                   model: str, source_sha256: str) -> dict:
    """料理と辞書からスナップショットの辞書を作る（まだ書き出さない）"""
    texts = [dish["text"] for dish in dishes]
    vectors = embed_documents(texts)
    if len(vectors) != len(dishes):
        raise BuildError(f"Embedding の件数（{len(vectors)}）と料理の件数（{len(dishes)}）が違います")

    dims = {len(v) for v in vectors}
    if len(dims) != 1:
        raise BuildError(f"ベクトルの次元がそろっていません：{sorted(dims)}")
    dim = dims.pop()

    chunks = [
        {
            "id": dish["id"],
            "text": dish["text"],
            "metadata": {key: dish.get(key, "") for key in METADATA_KEYS},
            "vector_b64": encode_vector(vector),
        }
        for dish, vector in zip(dishes, vectors)
    ]
    jst = timezone(timedelta(hours=9))
    return {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.now(jst).isoformat(timespec="seconds"),
        "embedding_model": model,
        "dim": dim,
        "source_sha256": source_sha256,
        "chunks": chunks,
        "dictionary": dictionary,
        "stats": {
            "chunk_count": len(chunks),
            "type0_count": len(dictionary.get("type0", [])),
            "type1_count": len(dictionary.get("type1", [])),
        },
    }


def find_secrets(text: str) -> list[str]:
    """秘密情報らしい文字列を探す（見つかったパターンの説明を返す）"""
    return [pattern.pattern for pattern in SECRET_PATTERNS if pattern.search(text)]


def write_snapshot(snapshot: dict, output: Path, expected_model: str, min_chunks: int) -> None:
    """検証してから、一時ファイル経由で書き出す。検証に失敗したら何も残さない"""
    text = json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n"

    secrets = find_secrets(text)
    if secrets:
        raise BuildError(f"秘密情報らしい文字列が含まれているため書き出しません：{secrets}")

    try:
        load_snapshot_dict(json.loads(text), expected_model=expected_model, min_chunks=min_chunks)
    except SnapshotError as e:
        raise BuildError(f"検証に失敗したため書き出しません：{e}") from e

    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + ".tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, output)  # 同じフォルダ内の置き換えは一瞬で終わる（中途半端な状態がない）
    finally:
        if temp.exists():
            temp.unlink()


def sha256_of(*paths: Path) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes())
    return digest.hexdigest()


def type1_hit_counts(dishes: list[dict], dictionary: dict) -> list[tuple[str, int]]:
    """TYPE_1 のパターンごとに、メタデータが部分一致する料理の件数を数える（T4の記録用）"""
    field_of = {"Region": "region", "season": "season", "use_case": "use_case"}
    counts = []
    for entry in dictionary.get("type1", []):
        key = field_of.get(entry["node_type"])
        hits = sum(1 for d in dishes if key and entry["param"] in d.get(key, ""))
        counts.append((entry["pattern_id"], hits))
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="スナップショット（data/snapshot.json）を作る")
    parser.add_argument("--dishes", default=str(DEFAULT_DISHES))
    parser.add_argument("--dictionary", default=str(DEFAULT_DICTIONARY))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--model", default=os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL))
    parser.add_argument("--min-chunks", type=int, default=DEFAULT_MIN_CHUNKS)
    args = parser.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv()

    dishes_path, dictionary_path = Path(args.dishes), Path(args.dictionary)
    dishes = json.loads(dishes_path.read_text(encoding="utf-8"))
    dictionary = json.loads(dictionary_path.read_text(encoding="utf-8"))
    print(f"料理：{len(dishes)}件 ／ 辞書：TYPE_0 {len(dictionary['type0'])}件・TYPE_1 {len(dictionary['type1'])}件")

    from langchain_openai import OpenAIEmbeddings
    embedder = OpenAIEmbeddings(model=args.model)

    try:
        snapshot = build_snapshot(dishes, dictionary, embed_documents=embedder.embed_documents,
                                  model=args.model, source_sha256=sha256_of(dishes_path, dictionary_path))
        write_snapshot(snapshot, Path(args.output), expected_model=args.model, min_chunks=args.min_chunks)
    except BuildError as e:
        print(f"エラー：{e}")
        return 1

    print(f"書き出しました：{args.output}（{snapshot['stats']['chunk_count']}件、{snapshot['dim']}次元）")
    print("TYPE_1 パターンごとのヒット件数（メタデータの部分一致）：")
    for pattern_id, hits in type1_hit_counts(dishes, dictionary):
        mark = "  ← 0件" if hits == 0 else ""
        print(f"  {pattern_id}: {hits}件{mark}")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
