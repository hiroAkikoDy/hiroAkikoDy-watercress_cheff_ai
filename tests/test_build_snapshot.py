"""
T2（#22）：スナップショット生成スクリプト（scripts/build_snapshot.py）のテスト。

本物の OpenAI は呼ばない（Embedding はテスト用の関数を渡す）。
対応：requirements.md G5.1「検証に通らないファイルを出力しない」・Avoid[秘密情報の混入]
"""
import json

import pytest

from app.snapshot import load_snapshot_dict
from scripts.build_snapshot import BuildError, build_snapshot, write_snapshot

MODEL = "test-embedding-model"


def _dishes(n):
    return [
        {"id": f"dish-{i:04d}", "dish_name": f"料理{i}", "text": f"料理{i}（熊本）説明{i}",
         "region": "熊本", "genre": "鍋料理", "section": "テスト", "season": "通年", "use_case": "鍋料理"}
        for i in range(1, n + 1)
    ]


DICTIONARY = {
    "type0": [{"pattern_id": "greeting", "keywords": ["こんにちは"], "response": "こんにちは🌿"}],
    "type1": [{"pattern_id": "use_nabe", "node_type": "use_case", "param": "鍋料理", "keywords": ["鍋"]}],
}


def _fake_embed(texts):
    """文章ごとに決まった3次元ベクトルを返す（本物の API の代わり）"""
    return [[float(i + 1), 1.0, 0.5] for i, _ in enumerate(texts)]


def test_build_produces_a_snapshot_that_loads(tmp_path):
    """生成したスナップショットが、本番の読み込み処理の検証に通る（往復の確認）"""
    output = tmp_path / "snapshot.json"
    snapshot = build_snapshot(_dishes(3), DICTIONARY, embed_documents=_fake_embed,
                              model=MODEL, source_sha256="abc")
    write_snapshot(snapshot, output, expected_model=MODEL, min_chunks=3)

    data = load_snapshot_dict(json.loads(output.read_text(encoding="utf-8")),
                              expected_model=MODEL, min_chunks=3)
    assert len(data.chunks) == 3
    assert data.type0_map == {"こんにちは": "こんにちは🌿"}


def test_invalid_snapshot_is_not_written_and_no_temp_file_left(tmp_path):
    """検証に失敗したら（件数不足）ファイルを書き出さず、一時ファイルも残さない"""
    output = tmp_path / "snapshot.json"
    snapshot = build_snapshot(_dishes(3), DICTIONARY, embed_documents=_fake_embed,
                              model=MODEL, source_sha256="abc")
    with pytest.raises(BuildError):
        write_snapshot(snapshot, output, expected_model=MODEL, min_chunks=190)
    assert not output.exists()
    assert list(tmp_path.iterdir()) == []


def test_snapshot_with_secret_like_text_is_rejected(tmp_path):
    """料理データにAPIキーのような文字列が紛れ込んでいたら書き出さない（分類A）"""
    dishes = _dishes(3)
    dishes[1]["text"] = "料理2 sk-proj-AbCdEfGhIjKlMnOpQrStUvWx1234567890"
    output = tmp_path / "snapshot.json"
    snapshot = build_snapshot(dishes, DICTIONARY, embed_documents=_fake_embed,
                              model=MODEL, source_sha256="abc")
    with pytest.raises(BuildError, match="秘密情報"):
        write_snapshot(snapshot, output, expected_model=MODEL, min_chunks=3)
    assert not output.exists()
