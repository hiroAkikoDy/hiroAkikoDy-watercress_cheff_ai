# tasks.md
プロジェクト名：クレソンAI スナップショットRAG化＋主要バグ修正
作成日：2026-12-24
前フェーズ：design.md ✅（2026-12-24 承認）
セキュリティ分類：A

---

## 担当の決め方（2026-12-24 古閑指示）

- **Kilo Code**：軽い作業（仕様が明確・局所的・既存コードの移植や置き換え）
- **Claude**：重い作業（設計判断を含む・複数ファイルにまたがる・並行処理や検索ロジック）
- **古閑**：APIキーが必要な実行・Renderの操作・最終確認

担当に関わらず、憲法を守る：テスト先行（Red確認→実装→Green）、Worktreeで分離、push後にCIグリーンで完了、Work_Reportを残す。

---

## GitHub Issue 計画

Issue番号はGitHubで作成したときに確定する（下表の T0〜T8 を対応づける）。

| ID | 内容 | 担当 | Worktree / ブランチ | 依存 | テスト目標 |
|---|---|---|---|---|---|
| **T0** | CI赤の原因の切り分けと修正（5/19以降のmainのfailure） | Claude | `worktree-issue-T0` / `fix/ci-green` | なし | CIグリーン（既存22件） |
| **T1** | Notionデータのparseと元データファイル作成（dishes.json・dictionary.json） | **Kilo** | `worktree-issue-T1` / `feat/snapshot-source` | T0 | 6件 |
| **T2** | スナップショット中核（SnapshotStore・SnapshotRetriever・QueryEmbedder）と生成スクリプト | Claude | `worktree-issue-T2` / `feat/snapshot-core` | T0（T1と並列） | 14件 |
| **T3** | Tool SelectorのspaCy除去・部分一致・TYPE_3統一 | **Kilo** | `worktree-issue-T3` / `refactor/tool-selector` | T0（T1・T2と並列） | 8件 |
| **T4** | スナップショットの実生成（Embedding APIを実行し、snapshot.jsonをコミット） | 古閑＋Claude | T2のブランチ上 | T1・T2 | AC1を実データで通す |
| **T5** | 本番の統合：rag/chat/__init__ の差し替え、keepalive・Neo4j撤去、バグ①⑦⑩、依存削除、review移動 | Claude | `worktree-issue-T5` / `feat/snapshot-integration` | T2・T3・T4 | 12件 |
| **T6** | バグ②：最初の質問を検索クエリに含める | **Kilo** | `worktree-issue-T6` / `fix/original-question` | T5 | 5件 |
| **T7** | バグ③：アレルギーを締切つきでレポートに反映 | Claude | `worktree-issue-T7` / `fix/allergy-report` | T5（T6と並列） | 7件 |
| **T8** | ドキュメント：AGENTS.mdのINV改正・README・local_tools/README | **Kilo** | `worktree-issue-T8` / `docs/inv-amendment` | T5（T6・T7と並列） | — |
| **T9** | 本番復帰：Render環境変数の整理・Resume・実測・Work_Report | 古閑＋Claude | main | T6・T7・T8 | 手動シナリオ5件 |

テスト目標の合計：新規 約52件＋既存（弱めずに改修）。

---

## 並列実行の設計

```
T0（CI緑化）
 ├─ T1（Kilo：元データ）──┐
 ├─ T2（Claude：中核）────┼─ T4（実生成）─┐
 └─ T3（Kilo：Tool Selector）────────────┴─ T5（Claude：統合）
                                              ├─ T6（Kilo：元の質問）
                                              ├─ T7（Claude：アレルギー）
                                              └─ T8（Kilo：ドキュメント）
                                                    └─ T9（本番復帰）
並列可：T1・T2・T3 ／ T6・T7・T8
直列：T0 → … → T5 → … → T9
```

**衝突を避けるための境界**：
- T6とT7はどちらもペルソナのプロンプトに関わる。**`persona_engine.py` を編集するのはT7だけ**。T6は `conditions["original_question"]` に値を入れるところまでとし、プロンプトへの反映はT7が `conditions` から読む。
- T1・T2・T3 は別々のファイルだけを触る（T2は `app/snapshot.py`・`scripts/build_snapshot.py`、T1は `scripts/parse_notion_blocks.py`・`data/source/`、T3は `tool_selector.py`）。
- T5より前に `app/routes/chat.py`・`app/rag.py` を触るタスクはない。

---

## Task.md（Kilo担当分は委任用の全文、Claude担当分は要点）

### T0：CI赤の原因の切り分けと修正（Claude）
- 手順：ローカルで `ruff check .`・`python -m compileall`・`pytest -q` を再現する → 原因を特定 → 最小の修正。原因がspaCyの導入なら、T3で消えるので一時的な対処にとどめる。
- 禁止：テストのskip・削除・閾値の緩和（憲法違反A）。
- 完了条件：mainへのPRでCIがグリーン。

---

### T1：Notionデータのparseと元データファイル作成（Kilo）

```markdown
### タスク名：Notionの生データから料理データと辞書の元ファイルを作る
作成日：2026-12-24
tasks.md参照：T1
セキュリティ分類：A
Worktree：worktree-issue-T1

Objective：
G1.1「190件以上の料理がスナップショットに含まれる」と G5「運用者が1コマンドで更新できる」の土台。
Notionの生データ（Git管理外）から、公開してよい本文とメタデータだけを取り出してGit管理のファイルにする。

Output format：
- scripts/parse_notion_blocks.py
  - 関数 parse_all_dishes(blocks: list[dict]) -> list[dict]
    （langchain_study/notion_to_neo4j.py の同名関数の処理を移植。挙動を変えない）
  - 関数 to_dish_records(dishes: list[dict]) -> list[dict]
    各要素のキー：id（"dish-0001"形式の連番）, dish_name, text, region, genre, section, season, use_case
    text は f"{dish_name}（{region}）{description}"（既存の投入スクリプトと同じ）
    season は "通年"、use_case は genre（既存と同じ）
  - CLI：python scripts/parse_notion_blocks.py --input <notion_blocksフォルダ> --output data/source/dishes.json
    出力の前に件数を表示し、190件未満なら終了コード1で止まり、ファイルを書かない
- data/source/dishes.json（UTF-8、ensure_ascii=False、indent=2）
- data/source/dictionary.json
  - langchain_study/setup_tool_selector.py の templates（TYPE_0、4件）と patterns（TYPE_1、17件）をそのまま移植
  - 形式：{"type0":[{"pattern_id","keywords","response"}], "type1":[{"pattern_id","node_type","param","keywords"}]}
- tests/test_parse_notion_blocks.py（6件）

Tool guidance：
使うもの：Python標準ライブラリ（json, argparse, pathlib）、pytest
使わないもの：neo4j、langchain、OpenAI、新しいpipパッケージ

Task boundary：
- 変更してよいファイル：上記の新規ファイルだけ
- dishes.json に Notionの id・created_by・parent・last_edited_by 等を含めない（分類A）
- 既存ファイル（notion_to_neo4j.py・setup_tool_selector.py）は変更しない
- 辞書のキーワードや応答文を勝手に増減・修正しない（移植のみ）

テスト（Red→Greenの順で。先にテストを書き、失敗を確認してから実装）：
1. 小さなブロックの例（見出し＋段落）から、料理1件が正しく取り出せる
2. to_dish_records の出力キーが決められた8つだけである
3. id が dish-0001 から連番になる
4. 出力に "created_by" "parent" "last_edited_by" という文字列が含まれない
5. 190件未満のとき CLI が終了コード1を返し、出力ファイルを作らない
6. dictionary.json の type0 が4件、type1 が17件で、キーワードが全て空でない文字列

完了条件：
- pytest 6件通過（既存テストも全件通過）
- 実データで実行：python scripts/parse_notion_blocks.py --input ../langchain_study/notion_blocks --output data/source/dishes.json
  → 「190件」と表示されること（2026-12-24 にparse関数で190件を確認済み）
- push後にCIグリーン、Work_Report提出（起点：計画/T1/採用）
```

---

### T2：スナップショット中核と生成スクリプト（Claude）
- 新規：`app/snapshot.py`（SnapshotStore・SnapshotRetriever・QueryEmbedder・RRF・文字2-gram）、`scripts/build_snapshot.py`、`tests/test_snapshot.py`、`tests/test_build_snapshot.py`
- テスト14件の内訳：
  - 読み込み検証（schema/dim/件数/モデル不一致で例外）4件
  - 1回だけ読み込む（AC8）1件
  - ベクトル検索の順位 1件
  - キーワード検索（「すき焼き」）1件
  - Embedding失敗時はキーワードのみ（AC2）1件
  - RRFの合成 1件
  - BaseRetriever互換（`invoke` で `Document` が返る）1件
  - 性能（190件で100ms以内）1件
  - build：検証失敗時に書き出さない・一時ファイルを残さない 2件
  - build：秘密情報パターンなし 1件
- テストはベクトルをモック（小さい次元の固定ベクトル）で作る。実APIは呼ばない。
- 境界：`app/rag.py`・`app/routes/` は触らない（T5で接続する）。

### T3：Tool SelectorのspaCy除去（Kilo）

```markdown
### タスク名：Tool SelectorからspaCyを外し、辞書の部分一致で分類する
作成日：2026-12-24
tasks.md参照：T3
セキュリティ分類：A
Worktree：worktree-issue-T3

Objective：
G2（外部依存を減らす）、INV_7（排他的に1つに分類）、INV_9・INV_11（分類できないものはTYPE_3）、INV_14（TYPE_2を使わない）。

Output format：
- tool_selector.py を改修
  - spacy の import と nlp の読み込みを削除
  - classify(question: str, type0_map: dict, type1_map: dict) -> Literal["TYPE_0","TYPE_1","TYPE_3"]
    判定：①type0_mapのキーワードが質問文に部分一致で含まれる→TYPE_0
          ②①でなければtype1_mapのキーワードが含まれる→TYPE_1
          ③それ以外→TYPE_3
    同じ段階で複数のキーワードが一致したら、長いキーワードを優先（同じ長さなら辞書の順番）
  - get_type0_response(question, type0_map) -> str（上と同じ一致規則。該当なしは既存の定型文）
  - 新規 match_type1(question, type1_map) -> dict | None（一致したパターンの {"node_type","param"}）
  - load_keyword_patterns（Neo4jから読む関数）と get_type1_response（Cypherを実行する関数）は削除する
    （TYPE_1の検索はT5でスナップショットから行う）
- tests/test_units.py の TestToolSelector を新しい仕様に合わせて改修し、tests/test_tool_selector.py に追加テスト

Tool guidance：
使うもの：Python標準ライブラリ、pytest
使わないもの：spacy、neo4j、形態素解析ライブラリ、新しいpipパッケージ

Task boundary：
- 変更してよいファイル：tool_selector.py、tests/test_units.py（TestToolSelectorのみ）、tests/test_tool_selector.py（新規）
- app/ 配下・requirements.txt は変更しない（T5で行う）
- 既存テストの「期待する分類結果」を緩めない。TYPE_2を期待していたテストはTYPE_3に置き換える（INV_14に沿った変更であり、緩和ではない）

テスト（8件。Red→Green）：
1. 「こんにちは」→ TYPE_0
2. 「韓国料理でクレソン」→ TYPE_1、match_type1 が {"node_type":"Region","param":"韓国"}
3. 「今夜どうしよう」→ TYPE_3
4. 「こんにちは、鍋に使いたい」→ TYPE_0（TYPE_0が優先：INV_7の排他性）
5. 「南インドのカレー」→ 長い「南インド」が優先される
6. 戻り値に "TYPE_2" が絶対に出ない（いくつかの入力で確認）
7. get_type0_response が該当なしのとき既定の定型文を返す
8. tool_selector モジュールを import しても spacy が sys.modules に入らない

完了条件：
- pytest 8件＋既存テスト通過
- push後にCIグリーン、Work_Report提出（起点：計画/T3/採用）
```

---

### T4：スナップショットの実生成（古閑＋Claude）
1. 古閑：`.env` に `OPENAI_API_KEY` がある状態で `python scripts/build_snapshot.py` を実行（Embedding 190件、費用はごく少額）。
2. 表示される件数（chunk 190、type0 4、type1 17）と検証結果を確認。
3. Claude：`data/snapshot.json` に秘密情報がないこと、サイズ（2〜3MB見込み）を確認してコミット。
4. 地域・季節キーワードの一致件数（TYPE_1ごとのヒット数）を表示し、0件のパターンを記録する（requirements.md「既存データの限界」）。

### T5：本番の統合（Claude）
- 改修：`app/rag.py`（SnapshotRetrieverでRAGチェーン、`get_retriever()`・`get_chain()`）、`app/__init__.py`（keepalive起動を削除、起動時にSnapshotStoreを読む）、`app/routes/chat.py`（バグ①⑦⑩、TYPE_1はスナップショットのメタデータで絞り込み）、`app/routes/report.py`（⑦のみ）、新規 `app/errors.py`
- 削除：`app/keepalive.py`、`rerank_by_final_score` の本番利用
- 移動：`app/routes/review.py` → `local_tools/review.py`（`scripts/run_review_local.py` を追従）
- 依存：`requirements.txt` から spacy・ja_core_news_sm・neo4j・langchain-neo4j・flask-httpauth を削除し、`requirements-local.txt` を新設
- 設定：`render.yaml` から NEO4J_* を削除、`ci.yml` の bandit の対象を更新
- テスト12件：/chat 200（AC5）、例外時に本文へ例外文が出ない（AC6、/chat・/chat_stream・/start_report）3件、TYPE_1で0件ならTYPE_3（⑩）、TYPE_1ヒット、TYPE_0、本番コードの禁止import（AC7）、keepaliveが存在しない、起動時の読み込み1回（AC8・統合）、/ が200、500字超は400（既存の維持）

### T6：バグ②（Kilo）

```markdown
### タスク名：TYPE_3の最初の質問を保存し、検索クエリに含める
作成日：2026-12-24
tasks.md参照：T6
セキュリティ分類：A
Worktree：worktree-issue-T6

Objective：
G1.3「最初の質問の意図が検索とレポートに反映される」（AC3）。

Output format：
- dialog_engine.py
  - build_rag_query(conditions: dict, original_question: str | None = None) -> str
    original_question があれば先頭に置き、続けて genre・usage を空白区切りで並べる。
    すべて無ければ "クレソン料理"（既存の挙動を維持）
- app/routes/chat.py（TYPE_3の分岐のみ）
  - dialog_turn が0のとき（TYPE_3の1往復目）、入力を session["original_question"] に保存する
  - build_rag_query に session["original_question"] を渡す
  - pending_report の conditions に "original_question" キーで値を入れる
  - レポート開始時（dialog_turn を0に戻すとき）に session["original_question"] を削除する
- tests/test_dialog_original_question.py（5件）

Tool guidance：
使うもの：既存のFlask・pytest（Flaskのtest_clientとsessionの操作）
使わないもの：新しいpipパッケージ

Task boundary：
- 変更してよいファイル：dialog_engine.py、app/routes/chat.py の TYPE_3 分岐の中だけ、tests/test_dialog_original_question.py（新規）
- persona_engine.py は変更しない（T7の担当。T6は conditions["original_question"] に値を入れるところまで）
- 質問の上限500字（既存）を変えない

テスト（5件。Red→Green）：
1. build_rag_query に original_question="すき焼きで余った" を渡すと、結果の先頭がそれになる
2. original_question が None のとき、既存のテストと同じ結果になる
3. /chat_stream に「すき焼きで余ったクレソンどうしよう」→「2人」→「和食」→「副菜」と送ると、
   検索に使われたクエリ（retrieverをモックして受け取った引数）に「すき焼き」が含まれる
4. レポート開始後、session に original_question が残らない
5. pending_report["conditions"]["original_question"] に最初の質問が入る

完了条件：
- pytest 5件＋既存テスト通過
- push後にCIグリーン、Work_Report提出（起点：バグ/INCIDENT-20261221-aura-deleted/採用）
```

### T7：バグ③（Claude）
- 改修：`app/cache.py`（`report_cache[sid]["interview"]` にインタビュー回答を保存）、`app/routes/report.py`（生成スレッドがアレルギー回答を最大30秒待つ。待ち時間は環境変数で変更可能にしてテストでは短縮）、`interviewer_engine.py`（`build_enhanced_conditions` を実際に使う。アレルギーを1問目に固定）、`persona_engine.py`（「お客さんの質問」（T6の `original_question`）と「使わない食材」をプロンプトに入れる。**不要な `time.sleep(5)` を削除**）
- テスト7件：締切内の「卵」が制約に入る（AC4）、「なし」はすぐ生成開始、締切後は注記が付く、生成スレッドがsessionではなくサーバー側の保存先を読む、インタビュー回答の保存がsession_idごとに分かれる（INV_18）、プロンプトに original_question が入る、プロンプトに「卵を使わない」が入る

### T8：ドキュメント（Kilo）

```markdown
### タスク名：不変条件の改正とドキュメントの食い違いの解消
作成日：2026-12-24
tasks.md参照：T8
セキュリティ分類：A
Worktree：worktree-issue-T8

Objective：
design.md §5 で承認された INV の改正を AGENTS.md に反映し、README と実装の食い違いをなくす。

Output format：
- AGENTS.md：design.md §5 の文言どおりに INV_2・4・5・10・14・17 を改正、INV_19 を新設。
  末尾の変更履歴に「| 2026-12-24 | /spec:feature | INV改正 | design.md §5（古閑承認） |」を追記
  技術スタック・ファイル構成の Neo4j・keepalive の記述を、スナップショット方式に書き換える
- README.md：アーキテクチャ図（Mermaid）からNeo4jを外す、「python app.py」→「python wsgi.py」、
  データ更新手順（parse→build→push）を追加、Renderのプラン表記を render.yaml（free）に合わせる
- local_tools/README.md（新規）：自己進化グラフ（agents/・review・rerank）がローカル道具であること、
  requirements-local.txt の使い方、Neo4j Aura Free を使う場合の注意（旧INV_2）

Tool guidance：
使うもの：Markdown、Mermaid
使わないもの：コードの変更（.py・.yaml・.html は一切触らない）

Task boundary：
- 変更してよいファイル：AGENTS.md、README.md、local_tools/README.md
- design.md §5 にない INV を変更しない。文言を勝手に言い換えない
- INV_13（MC役）の食い違いはスコープ外（記述を変えない）

完了条件：
- 文中に "keepalive" "Neo4jVector" "INV_5" の現行説明が残っていない（全文検索の結果を Work_Report に貼る：第7条）
- push後にCIグリーン、Work_Report提出（起点：計画/T8/採用）
```

### T9：本番復帰（古閑＋Claude）
1. Render：Environment から `NEO4J_URI`・`NEO4J_USERNAME`・`NEO4J_PASSWORD` を削除 → mainへのマージで自動デプロイ → **Resume**。
2. 手動シナリオ5件：「こんにちは」（TYPE_0）／「韓国料理」（TYPE_1）／「すき焼きで余ったクレソン」→問診→レポート（UC1、元の質問の反映を確認）／インタビューで「卵」（UC3）／/chat フォールバック（ブラウザの開発者ツールで /chat_stream を失敗させる）。
3. Metrics：起動直後のメモリと24時間後を比較（増え続けないこと。spaCy除去の効果を記録）。
4. Work_Report を作成（起点：バグ/INCIDENT-20261221-aura-deleted/採用）。PLAN.md の変更履歴に「クローズ」を追記。

---

## 変更履歴
| 日付 | 発見フェーズ | 変更内容 | 理由 |
|---|---|---|---|
| 2026-12-24 | 初版 | 作成 | /spec:feature Step 3 |
| 2026-12-24 | 実装（T3） | T3：`load_keyword_patterns`・`get_type1_response` は**削除せず**、spaCyを使わない互換関数として残す。削除はT5で行う | 両関数は app/rag.py・app/routes/chat.py から使われており、T3で消すとT5マージまでの間 main のアプリが起動できなくなるため（古閑の全承認 2026-12-24 に基づき記録） |
| 2026-12-24 | 実装（T3） | T3テスト8：「import後に spacy が sys.modules に無い」を**別プロセスでimportして**確認する形にする | 既存の test_units.py がテスト全体で spaCy のモックを sys.modules に入れており、同一プロセスでは判定できないため（意図は同じで、確認はより厳密） |
| 2026-12-24 | 実装（T3） | T3：test_units.py 冒頭の spaCy モック（sys.modules への注入）を削除する | spaCy を使わなくなり不要。残すと「spaCyが無くても動く」ことを隠してしまうため |
| 2026-12-24 | 実装（T6） | T6テスト3：「2人」「和食」「副菜」の4通ではなく、「すき焼き…」「2人」「和食」の**3通**でレポートが始まる形にする | 1往復目が最初の質問に使われ、3往復目で `is_complete`（INV_12：最大3往復）が成立するため、4通目の「副菜」は問診に使われない。確認する内容（検索クエリに「すき焼き」が入る）は同じ |
| 2026-12-24 | 実装（T6） | T6の境界を広げる：問診中（`dialog_turn > 0`）の入力は Tool Selector に回さず TYPE_3 として扱う（バグ⑪）。テスト6を追加 | 問診の答え「和食」が TYPE_1（和食・2件）に分類され、問診が途中で切れて AC3 のシナリオが成立しなかったため。分類の前の1か所だけの変更（TYPE_3 分岐の外） |
| 2026-12-24 | 実装（T6） | T6：レポート開始時に `session["dialog_conditions"]` も消す | 消さないと、次の相談で前の人数・ジャンルが残り、問診が1往復で終わってしまうため（TYPE_3 分岐の中の変更） |
| 2026-12-24 | 実装（T8） | T8：README の起動方法を「python wsgi.py」ではなく「flask --app wsgi run --port 5000」にする | wsgi.py には `if __name__ == "__main__":` が無く、`python wsgi.py` は何も起動せずに終了する（実行して確認）。コードを変えずに済む Flask 標準のコマンドを採用 |
| 2026-12-24 | 実装（T8） | T8の境界を広げる：wsgi.py のコメント1行（「keepalive起動済み」→「スナップショット読み込み済み」）を直す | 完了条件「keepalive の現行説明が残っていない」を満たすため。コードの動作は変わらない |
