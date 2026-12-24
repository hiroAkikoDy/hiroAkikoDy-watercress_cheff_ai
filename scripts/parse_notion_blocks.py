"""
Notionの生データ（notion_blocks/*.json）から、料理データの元ファイル（data/source/dishes.json）を作る。

スナップショットRAG化（specs/design.md §1.1 の (1) parse）の最初の段階。

- Notionの生データには、NotionのユーザーIDやページIDなどの内部情報が含まれる。
  公開リポジトリに同梱するのは、料理名・本文・地域などの「公開してよい情報」だけにする（分類A）。
- 解析の処理は langchain_study/notion_to_neo4j.py の parse_all_dishes を移植したもの。
  既存のNeo4j投入と同じ190件が得られるよう、挙動は変えていない。

使い方：
    python scripts/parse_notion_blocks.py --input ../langchain_study/notion_blocks --output data/source/dishes.json
"""
import argparse
import json
import re
import sys
from pathlib import Path

# 料理データとして最低限そろっているべき件数（requirements.md G1.1）
MIN_DISH_COUNT = 190

# 出力レコードに含めてよいキー（これ以外は書き出さない）
RECORD_KEYS = ("id", "dish_name", "text", "region", "genre", "section", "season", "use_case")


def get_text_from_block(block: dict) -> str:
    """Notionブロックの本文（rich_textのplain_text）を1つの文字列にする"""
    block_type = block.get("type", "")
    rich_texts = block.get(block_type, {}).get("rich_text", [])
    return "".join(rt.get("plain_text", "") for rt in rich_texts)


def parse_all_dishes(blocks: list[dict]) -> list[dict]:
    """
    Notionのブロック列を上から順に読み、料理の一覧を返す。

    Notionページの書き方（2パターン）：
      A. 見出し3「料理名（地域）」 → 段落「特徴：…」
         （直前に段落「ジャンル：…」があれば、その料理のジャンルになる）
      B. 箇条書き「1. 料理名（地域）| ジャンル | 説明」
    見出し2 は区分（section）として、後に続く料理に付ける（「まとめ」は除く）。
    """
    documents = []
    current_section = ""
    pending_genre = None
    current_dish = None

    for block in blocks:
        block_type = block.get("type", "")

        if block_type == "heading_2":
            text = get_text_from_block(block).strip()
            if text and "まとめ" not in text:
                current_section = text

        elif block_type == "paragraph":
            text = get_text_from_block(block).strip()
            if text.startswith("ジャンル:") or text.startswith("ジャンル："):
                pending_genre = text.split(":", 1)[-1].split("：", 1)[-1].strip()
            elif text.startswith("特徴:") or text.startswith("特徴："):
                desc = text.split(":", 1)[-1].split("：", 1)[-1].strip()
                if current_dish is not None:
                    current_dish["description"] = desc
                    documents.append(current_dish)
                    current_dish = None

        elif block_type == "heading_3":
            text = get_text_from_block(block).strip()
            region = ""
            match = re.search(r"[（(](.+?)[）)]", text)
            if match:
                region = match.group(1)

            current_dish = {
                "dish_name": text,
                "section": current_section,
                "region": region,
                "genre": pending_genre or "",
                "description": "",
            }
            pending_genre = None

        elif block_type == "bulleted_list_item":
            text = get_text_from_block(block).strip()
            if not text:
                continue

            match_num = re.match(r"(\d+)\.\s*", text)
            if not match_num:
                continue

            parts = text.split("|")
            if len(parts) < 2:
                continue

            name_part = parts[0].strip()
            num_match = re.match(r"\d+\.\s*", name_part)
            if num_match:
                name_part = name_part[num_match.end():].strip()

            genre = parts[1].strip() if len(parts) > 1 else ""
            description = parts[2].strip() if len(parts) > 2 else ""

            region = ""
            match = re.search(r"[（(](.+?)[）)]", name_part)
            if match:
                region = match.group(1)

            documents.append({
                "dish_name": name_part,
                "section": current_section,
                "region": region,
                "genre": genre,
                "description": description,
            })

    if current_dish and current_dish.get("description"):
        documents.append(current_dish)

    return documents


def to_dish_records(dishes: list[dict]) -> list[dict]:
    """
    解析結果を、同梱用のレコード（決められた8つのキーだけ）に変換する。

    - 説明文（description）が空の料理は除く（既存の投入スクリプトと同じ）。
    - text・season・use_case の作り方は notion_to_neo4j.py と同じにしてある。
      こうしておくと、以前のNeo4jのChunkと同じ文章でEmbeddingを作れる。
    """
    records = []
    for dish in dishes:
        if not dish.get("description"):
            continue
        number = len(records) + 1
        record = {
            "id": f"dish-{number:04d}",
            "dish_name": dish["dish_name"],
            "text": f"{dish['dish_name']}（{dish['region']}）{dish['description']}",
            "region": dish["region"],
            "genre": dish["genre"],
            "section": dish["section"],
            "season": "通年",
            "use_case": dish["genre"],
        }
        # 決められたキー以外が紛れ込まないことを、ここでも保証する
        records.append({key: record[key] for key in RECORD_KEYS})
    return records


def load_blocks(input_dir: Path) -> list[dict]:
    """notion_blocks フォルダの page_*.json を名前順に読み、ブロックを1列につなげる"""
    blocks = []
    for path in sorted(input_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        blocks.extend(data.get("results", []))
    return blocks


def main(argv: list[str] | None = None) -> int:
    """CLIの入口。成功したら0、件数不足などで止めたら1を返す"""
    parser = argparse.ArgumentParser(description="Notionの生データから dishes.json を作る")
    parser.add_argument("--input", required=True, help="notion_blocks フォルダのパス")
    parser.add_argument("--output", required=True, help="出力する dishes.json のパス")
    args = parser.parse_args(argv)

    input_dir = Path(args.input)
    output = Path(args.output)

    if not input_dir.is_dir():
        print(f"エラー：入力フォルダがありません：{input_dir}")
        return 1

    records = to_dish_records(parse_all_dishes(load_blocks(input_dir)))
    print(f"料理データ：{len(records)}件")

    if len(records) < MIN_DISH_COUNT:
        print(f"エラー：{MIN_DISH_COUNT}件未満のため、ファイルを書き出しません")
        return 1

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"書き出しました：{output}")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
