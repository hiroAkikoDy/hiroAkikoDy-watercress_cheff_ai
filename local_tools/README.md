# ローカル道具（自己進化グラフ）

このフォルダと、関連する agents/・scripts/ の Neo4j 系スクリプトは **手元のPCで動かす道具** です。
本番（Render）では動かしません。本番コードからは import しません（AGENTS.md INV_19。
tests/test_chat_routes.py の禁止importテストで確認しています）。

## なぜローカル道具になったのか

2026-12-21 に Neo4j Aura Free のデータベース（Instance01）が削除され、本番は外部DBを使わない
スナップショット方式に移行しました（2026-12-24、specs/ と docs/incident_20261221_aura_deleted/ を参照）。
レシピの構造化やレビューといった「グラフを育てる」作業は、本番の応答に必須ではないため、
必要なときに手元で動かす道具として残しています。

## 含まれるもの

| 場所 | 役割 |
|---|---|
| local_tools/review.py | 自己進化グラフのレビュー画面（StagedChange の承認・却下）。ベーシック認証つき |
| scripts/run_review_local.py | レビュー画面を http://localhost:5001/review で起動する |
| agents/ | レシピ構造化エージェント（Recipe Extractor）など。Neo4j に書き込む |
| scripts/init_evolution_schema.cypher・run_cypher.py・verify_evolution_schema.py | 自己進化グラフのスキーマ作成・確認 |
| langchain_study/ | 学習・実験用（Neo4j への投入・検索など） |

検証スコアで検索結果を並べ替える処理（`rerank_by_final_score`）は、本番の app/rag.py から削除しました
（T5 / #25、コミット aa8e60b）。必要になったら、その1つ前のコミット（abdd29b）の app/rag.py から取り出せます。

## 準備

```bash
# 本番の依存＋ローカル道具の依存（neo4j・langchain-neo4j・flask-httpauth）
pip install -r requirements-local.txt
```

`.env` に次を追加します（Gitには入れない：INV_3）。

```env
NEO4J_URI=neo4j+s://xxxxxxxx.databases.neo4j.io
NEO4J_USERNAME=xxxxxxxx
NEO4J_PASSWORD=あなたのNeo4jパスワード
REVIEW_USER=admin
REVIEW_PASSWORD=推測されにくいパスワード
```

> REVIEW_PASSWORD を設定しないと、初期値（changeme）のままになります。必ず設定してください。

## 使い方

```bash
# スキーマの作成（初回のみ）と確認
python scripts/run_cypher.py scripts/init_evolution_schema.cypher
python scripts/verify_evolution_schema.py

# レビュー画面
python scripts/run_review_local.py
# → http://localhost:5001/review
```

## Neo4j Aura Free を使う場合の注意（旧 INV_2）

Aura Free では **データベース名＝ユーザー名** です（通常の Neo4j の "neo4j" ではない）。
ドライバーやセッションを作るときは、必ず次のように指定してください。

```python
driver.session(database=os.getenv("NEO4J_USERNAME"))
```

指定しないと `DatabaseNotFound` になります。agents/base.py の `DB_NAME` はこの値を使っています。

また、Aura Free は一定期間使わないと一時停止され、さらに放置すると **削除** されます
（2026-12-21 の障害の原因）。大事なデータは Notion の生データ（langchain_study/notion_blocks/）や
data/source/ から作り直せる状態を保ってください。
