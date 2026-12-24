"""
T1（#21）：Notionの生データから料理データと辞書の元ファイルを作る処理のテスト。

Red/Green TDD：このテストを先に書き、失敗を確認してから実装する。
"""
import json
from pathlib import Path

from scripts.parse_notion_blocks import main, parse_all_dishes, to_dish_records

REPO_ROOT = Path(__file__).resolve().parent.parent
DICTIONARY_PATH = REPO_ROOT / "data" / "source" / "dictionary.json"


def _block(block_type, text):
    """Notion APIのブロック1件を、テストに必要な最小の形で作る"""
    return {
        "type": block_type,
        "id": "notion-block-id-should-not-leak",
        "created_by": {"object": "user", "id": "notion-user-id"},
        "parent": {"type": "page_id", "page_id": "notion-page-id"},
        "last_edited_by": {"object": "user", "id": "notion-user-id"},
        block_type: {"rich_text": [{"plain_text": text}]},
    }


def _sample_blocks():
    """見出し（地域）＋ジャンル＋料理名＋特徴 の並びで、料理1件分"""
    return [
        _block("heading_2", "アジアのクレソン料理"),
        _block("paragraph", "ジャンル：鍋料理"),
        _block("heading_3", "クレソンのすき焼き（熊本）"),
        _block("paragraph", "特徴：甘辛い割り下でさっと煮る"),
    ]


def test_parse_single_dish_from_heading_and_paragraph():
    """1. 見出し＋段落から料理1件が正しく取り出せる"""
    dishes = parse_all_dishes(_sample_blocks())
    assert len(dishes) == 1
    dish = dishes[0]
    assert dish["dish_name"] == "クレソンのすき焼き（熊本）"
    assert dish["section"] == "アジアのクレソン料理"
    assert dish["region"] == "熊本"
    assert dish["genre"] == "鍋料理"
    assert dish["description"] == "甘辛い割り下でさっと煮る"


def test_record_keys_are_exactly_the_eight_allowed():
    """2. to_dish_records の出力キーが決められた8つだけである"""
    records = to_dish_records(parse_all_dishes(_sample_blocks()))
    assert set(records[0].keys()) == {
        "id", "dish_name", "text", "region", "genre", "section", "season", "use_case",
    }
    # text・season・use_case は既存の投入スクリプト（notion_to_neo4j.py）と同じ作り方
    assert records[0]["text"] == "クレソンのすき焼き（熊本）（熊本）甘辛い割り下でさっと煮る"
    assert records[0]["season"] == "通年"
    assert records[0]["use_case"] == "鍋料理"


def test_record_ids_are_sequential():
    """3. id が dish-0001 から連番になる"""
    blocks = _sample_blocks() + [
        _block("heading_3", "クレソンサラダ（フランス）"),
        _block("paragraph", "特徴：レモンとオリーブオイルで和える"),
    ]
    records = to_dish_records(parse_all_dishes(blocks))
    assert [r["id"] for r in records] == ["dish-0001", "dish-0002"]


def test_records_do_not_contain_notion_internal_fields():
    """4. 出力にNotionの内部情報（created_by・parent・last_edited_by・ブロックid）が含まれない（分類A）"""
    records = to_dish_records(parse_all_dishes(_sample_blocks()))
    dumped = json.dumps(records, ensure_ascii=False)
    for forbidden in ("created_by", "parent", "last_edited_by",
                      "notion-block-id-should-not-leak", "notion-user-id", "notion-page-id"):
        assert forbidden not in dumped


def test_cli_fails_without_writing_when_fewer_than_190(tmp_path):
    """5. 190件未満のとき CLI が終了コード1を返し、出力ファイルを作らない"""
    input_dir = tmp_path / "notion_blocks"
    input_dir.mkdir()
    (input_dir / "page_1.json").write_text(
        json.dumps({"results": _sample_blocks()}, ensure_ascii=False), encoding="utf-8"
    )
    output = tmp_path / "out" / "dishes.json"

    code = main(["--input", str(input_dir), "--output", str(output)])

    assert code == 1
    assert not output.exists()


def test_dictionary_has_expected_patterns():
    """6. dictionary.json の type0 が4件、type1 が17件で、キーワードが全て空でない文字列"""
    data = json.loads(DICTIONARY_PATH.read_text(encoding="utf-8"))
    assert len(data["type0"]) == 4
    assert len(data["type1"]) == 17
    for entry in data["type0"]:
        assert set(entry.keys()) == {"pattern_id", "keywords", "response"}
        assert entry["response"].strip()
    for entry in data["type1"]:
        assert set(entry.keys()) == {"pattern_id", "node_type", "param", "keywords"}
    for entry in data["type0"] + data["type1"]:
        assert entry["keywords"]
        assert all(isinstance(k, str) and k.strip() for k in entry["keywords"])
