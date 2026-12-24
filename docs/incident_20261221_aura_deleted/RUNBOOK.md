# 作業手順書：Neo4j Aura新規作成 → データ再投入 → Render復旧

対象：古閑（夕方〜夜に実施） ／ 所要目安：60〜90分 ／ 計画書：[PLAN.md](PLAN.md)

注意：
- パスワード・APIキーを、チャット・Git・スクリーンショットに出さない（INV_3）。
- コマンドはPowerShellまたはGit Bashで、リポジトリのルートから実行する。
- 各ステップの「✅ 確認」が取れてから次へ進む。詰まったらその状態のまま、画面の文言とエラー全文をClaudeに貼る。

---

## 0. 事前準備（5分）

### 0-1. 再投入に必要なファイルをGitで保全する（最重要）
`notion_to_neo4j.py` と `notion_blocks/*.json` は未追跡で、消えると取り戻せない。

```bash
cd "c:/Users/Koga Hiroaki/Desktop/hiroaki_/workingFolder/chatgpt_kaiwa_workspace"
git status --short langchain_study/notion_to_neo4j.py langchain_study/notion_blocks
ls langchain_study/notion_blocks        # page_1.json ... が6件あること
```
✅ 確認：JSONが6件ある（本調査時点では 6件）。
ここでは**まだコミットしない**。コミットはClaudeに依頼するか、手順 6 で行う（Co-Authored-Byなど規約があるため）。ただし**フォルダをコピーしてバックアップ**はしておく：
```bash
cp -r langchain_study/notion_blocks ~/Desktop/notion_blocks_backup
```

### 0-2. 実行用の作業場所を決める
最新コード（origin/main）が入っているのは入れ子の `watercress_cheff_ai/` フォルダ。以降はこちらを使う。
```bash
cd watercress_cheff_ai
git pull origin main        # 最新化（fbf65ef以降）
git log --oneline -1
```
✅ 確認：直近コミットが `feat: add invariant declaration preamble...` 以降であること。

### 0-3. Python環境
```bash
python --version            # 3.11以上（CIは3.11）
pip install -r requirements.txt --break-system-packages
```
（`--break-system-packages` はこの環境の規約。仮想環境を使うなら不要）

### 0-4.（任意）Renderを止めておく
Render → サービス → Settings → **Suspend Service**。復旧完了後に **Resume**。
再起動の通知メールを避けたい場合のみ。

---

## 1. 新しいAura Freeインスタンスを作る（10分）

1. https://console.neo4j.io にログイン（メールの案内どおり、新規Free Instanceの作成は可能）。
2. **Create instance** → **AuraDB Free** を選択。
3. 作成直後に表示される **Username / Password / Connection URI** が出る画面で、
   **「Download and continue」で認証情報ファイルをダウンロード**する（パスワードはこの時しか表示されない）。
4. インスタンスが **Running** になるまで待つ（数分）。

✅ 確認：
- Connection URIが `neo4j+s://xxxxxxxx.databases.neo4j.io` 形式
- Username と **インスタンスID（xxxxxxxx）** が同じか見比べる。
  - 同じ → INV_2（database = NEO4J_USERNAME）をそのまま使える
  - 違う → **ここで作業を止めて**Claudeに連絡（コード側の `database` 指定を見直す必要あり）

⚠️ ダウンロードしたtxtは `Neo4j-xxxx-Created-....txt`。**Gitに入れない**。作業後は安全な場所へ移す。

---

## 2. ローカル `.env` を新しい接続情報にする（3分）

`watercress_cheff_ai/.env`（Gitに入っていないこと：INV_3）を編集：

```
NEO4J_URI=neo4j+s://<新しいID>.databases.neo4j.io
NEO4J_USERNAME=<新しいユーザー名>
NEO4J_PASSWORD=<新しいパスワード>
ZAI_API_KEY=（既存のまま）
OPENAI_API_KEY=（既存のまま）
SECRET_KEY=（既存のまま）
```

接続確認：
```bash
python -c "
import os
from dotenv import load_dotenv
from neo4j import GraphDatabase
load_dotenv()
d = GraphDatabase.driver(os.getenv('NEO4J_URI'), auth=(os.getenv('NEO4J_USERNAME'), os.getenv('NEO4J_PASSWORD')))
d.verify_connectivity()
print('接続OK')
with d.session(database=os.getenv('NEO4J_USERNAME')) as s:
    print(s.run('RETURN 1 AS ok').single()['ok'])
d.close()
"
```
✅ 確認：`接続OK` と `1` が出る。

---

## 3. データ再投入（20〜40分）

順序が重要。**1→2→3→…の順**に実行する。各完了後に件数確認。

### 3-1. 料理データ（Chunk＋ベクトル/キーワードインデックス）
`Neo4jVector.from_documents` がインデックス `watercress_index` と `watercress_keyword_index` も作成する。
```bash
cd ../langchain_study        # ← 親側の未追跡スクリプトがある場所
python notion_to_neo4j.py
```
- OpenAI Embeddingを呼ぶ（190件程度＝ごく少額）。50件ずつバッチ、各2秒待機。
- 末尾に「検索テスト1〜3」が出る。

✅ 確認（件数）：スクリプト出力の `有効な料理データ: NNN件` と `投入完了: NNN件`。目標は 190件以上。
> もし `DATA_DIR が存在しません` と出たら、スクリプトの `DATA_DIR`（`notion_to_neo4j.py` 冒頭）が指すパスを確認し、`langchain_study/notion_blocks` を指しているか見る。

⚠️ **このスクリプトは冪等ではない**（再実行で重複する）。失敗して再実行する前に Neo4j Browser で `MATCH (c:Chunk) DETACH DELETE c` を実行してやり直す（空DBなので安全）。

### 3-2. Tool Selector辞書（QueryPattern / ResponseTemplate）
INV_10：辞書はNeo4j管理。これが無いとTYPE_0/TYPE_1が動かない。
```bash
python setup_tool_selector.py
```
✅ 確認（Neo4j Browser）：
```cypher
MATCH (q:QueryPattern) RETURN count(q);
MATCH (r:ResponseTemplate) RETURN count(r);
```
両方1件以上。

### 3-3. 自己進化グラフのスキーマ（StagedChange / BackfillTask）
```bash
cd ../watercress_cheff_ai
python scripts/run_cypher.py scripts/init_evolution_schema.cypher
python scripts/verify_evolution_schema.py
```
✅ 確認：verifyスクリプトがOKを出す。
（`run_cypher.py` の引数仕様が違う場合は、ファイル冒頭の使い方を確認。エラー全文をClaudeに）

### 3-4. レシピ系スキーマ（任意：Recipe/Ingredient/…）
フライホイールやレビュー画面を再び使う場合のみ。
```bash
python ../langchain_study/setup_recipe_schema.py
```
レシピの構造化抽出（`scripts/test_recipe_extractor.py` → `/review` で承認）は、**サービス復旧後に**ゆっくりやる。今夜は不要。

### 3-5. Dish/Region グラフ（任意）
`neo4j_graph_setup.py`（Chunk→Dishのグラフ化）が本番に必要だったかは**未確認**。
アプリ本体（`app/rag.py`・`tool_selector.py`）はChunkを使う。まずスキップして、3-6の動作確認で問題が出たらClaudeに相談。

### 3-6. ローカル動作確認
```bash
cd ../watercress_cheff_ai
python wsgi.py        # または: python -m flask --app wsgi run --port 5000
```
ブラウザで http://localhost:5000 を開き、次を試す：

| 入力 | 期待 |
|---|---|
| 「こんにちは」 | 定型応答が即返る（TYPE_0・RAG/LLMを使わない：INV_8） |
| 「韓国料理でクレソンを使いたい」 | 出典付きの回答がストリーミングで返る |
| 「今日の天気は？」 | 「クレソンの使い方についてお気軽にどうぞ😊」 |

✅ 確認：3つとも期待どおり。ログに `Neo4j接続成功` と `Tool Selector辞書読み込み完了 (TYPE_0: n件, TYPE_1: n件)` が出る。

---

## 4. Renderの環境変数を差し替える（10分）

1. Render → サービス `hiroAkikoDy-watercress_cheff_ai` → **Environment**。
2. 次の3つを新しい値に更新（`sync:false` の項目なのでダッシュボードで手入力）：
   - `NEO4J_URI`
   - `NEO4J_USERNAME`
   - `NEO4J_PASSWORD`
3. 他（`ZAI_API_KEY` `OPENAI_API_KEY` `SECRET_KEY`）は変更しない。
4. **Save Changes** → 自動で再デプロイされる。Suspendしていた場合は **Resume**。

✅ 確認：Logsに次が順に出る：
```
Neo4jに接続中...
Neo4j接続成功
Retriever作成完了
RAGチェーン構築完了
Tool Selector辞書読み込み完了 ...
Neo4j keepaliveスレッド開始
```
`RAGシステムの初期化に失敗しました` が**出ない**こと。

---

## 5. 本番での最終確認（10分）

1. デモURL https://hiroakikody-watercress-cheff-ai.onrender.com で、3-6と同じ3パターンを実行。
2. Render → **Metrics → Memory**：復旧後、右肩上がりが止まり平坦になる（数時間〜翌朝に再確認）。
3. 翌朝：Events に新しい `Instance failed` が無いこと。
4. Neo4j Browser で欠落確認：
```cypher
MATCH (c:Chunk) RETURN count(c);                         // 190以上
MATCH (q:QueryPattern) RETURN count(q);                  // 1以上
SHOW INDEXES YIELD name, state WHERE name STARTS WITH 'watercress' RETURN name, state;  // ONLINE
```

---

## 6. 後片付け・記録（10分）

- [ ] ダウンロードした認証情報txtを安全な場所へ。リポジトリ配下に置かない。
- [ ] Renderのメモリ・エラーが落ち着いたことを確認（§5-2,3）。
- [ ] **Claudeに「復旧完了」と伝える**。次を依頼する：
  - `notion_to_neo4j.py` / `notion_blocks/` のコミット（保全）
  - Work_Report作成（起点：バグ/INCIDENT-20261221-aura-deleted/採用）
  - Step B（再発防止）を `/spec:bug` で仕様化 → Kilo Codeへ委任
- [ ] Neo4jの旧スキーマで失われた可能性があるもの（承認済みRecipe・フライホイール重み）を、必要なら別途再作成する判断をする。

---

## 7. うまくいかないとき

| 症状 | 原因の候補 | 対処 |
|---|---|---|
| `Could not connect to Neo4j database` | URI/パスワードの打ち間違い、インスタンス未Running | 手順2の接続確認コードで切り分け |
| `DatabaseNotFound` | `NEO4J_USERNAME` が実際のDB名と違う（INV_2） | コンソールでDB名を確認。**手順を止めてClaudeへ** |
| 検索結果が0件 | インデックスがまだPopulating | `SHOW INDEXES` が `ONLINE` になるまで待つ |
| `notion_to_neo4j.py` が途中で失敗 | OpenAIのレート制限/キー | 空にしてから再実行（手順3-1の注意参照） |
| 回答が空（0バイト） | GLM推論モードのトークン枯渇（INV_1/6） | `LLM_MAX_TOKENS` が2048以上か確認 |
| Renderで同じメモリ超過が再発 | 初期化の失敗が続いている | Logsの `初期化に失敗` の原因を確認。DB接続情報を再確認 |

## 変更履歴
| 日付 | 発見フェーズ | 変更内容 | 理由 |
|---|---|---|---|
| 2026-12-21 | 初版 | 作成 | インシデント対応 |
| 2026-12-24 | 技術レビュー（改修方針決定） | 本手順書の §1〜5（Aura作成・再投入・Render環境変数差し替え）は**実施不要**。実施するのは §0-1（notion_blocksのバックアップ）と §0-4（Render Suspend）のみ | スナップショット方式への移行を決定（PLAN.md変更履歴参照） |
