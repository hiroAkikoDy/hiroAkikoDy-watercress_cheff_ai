# 🌿 ナナカファーム クレソン料理AI

> 熊本県産クレソンを手に取ったあなたに、今夜の食卓で使いこなせるレシピをご提案します。

[![Python](https://img.shields.io/badge/Python-3.11-blue)](https://python.org)
[![Flask](https://img.shields.io/badge/Flask-3.1.0-green)](https://flask.palletsprojects.com)
[![LangChain](https://img.shields.io/badge/LangChain-RAG-orange)](https://python.langchain.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**デモ：** https://hiroakikody-watercress-cheff-ai.onrender.com

---

## 概要

熊本でクレソンを栽培するナナカファームが開発した、
個人客（BtoC）向けのクレソン料理アドバイザーWebアプリです。

「クレソンを買ってきたけど今夜どう使おう」
「すき焼きで余ったクレソンどうしよう」

そんな疑問に、世界19ジャンル190品超のクレソン料理データから
RAG（検索拡張生成）が最適なレシピを提案します。

> 2026-12-24：Neo4j Aura Free のデータベース削除をきっかけに、本番は外部DBを使わない
> 「スナップショットRAG」（料理データ・ベクトル・辞書を1ファイルに同梱）に移行しました。
> 経緯は [docs/incident_20261221_aura_deleted/](docs/incident_20261221_aura_deleted/) と [specs/](specs/) を参照。

---

## スクリーンショット

| チャットUI | 出典展開 | レポート完成 |
|---|---|---|
| ![チャットUI](docs/screenshots/chat-ui.png) | ![出典展開](docs/screenshots/sources-expanded.png) | ![レポート完成](docs/screenshots/report-complete.png) |

> スクリーンショットは準備中です。実際の画面はデモをご覧ください。

---

## 特徴

- **スナップショットRAG**：同梱データ（data/snapshot.json）でハイブリッド検索（ベクトル＋キーワード）。外部DBなし
- **ストリーミング応答**：回答が生成されるたびにリアルタイム表示
- **出典表示**：同梱の料理データに基づいた根拠ある回答
- **アレルギー反映**：レポート作成中のインタビューで聞いた食材を、レポートで使わない
- **BtoC設計**：家庭料理レベルでわかりやすい説明
- **スマートフォン対応**：直売会でその場で使えるUI

---

## アーキテクチャ

```mermaid
flowchart TB
    U[ユーザーの質問] --> F[Flask /chat_stream]
    F --> TS[Tool Selector]
    TS -->|TYPE_0 挨拶| R0[定型応答を返却]
    TS -->|TYPE_1 キーワード| R1[料理データを地域・季節・用途で絞り込み]
    R1 -->|1件以上| L1[料理の一覧を返却]
    R1 -->|0件| D
    TS -->|TYPE_3 対話| D[対話エンジン]
    D -->|条件収集中| Q[追加質問]
    D -->|条件完了| RAG[Hybrid Search]
    RAG -->|レポート生成| RP[非同期レポート]
    IV[インタビュアーAI<br/>アレルギーを最大30秒待つ] --> RP
    RP --> DONE[レポート完成]
    FB[Flask /chat<br/>フォールバック] --> RAG
    RAG --> LLM[Z.ai GLM-4.7-Flash]
    LLM --> STR[回答]

    subgraph スナップショット（data/snapshot.json・起動時に1回だけ読み込み）
        HS[Hybrid Search]
        VS[ベクトル検索<br/>OpenAI Embeddings]
        KS[キーワード検索<br/>文字2-gram・IDF]
        HS --- VS
        HS --- KS
    end

    RAG --> HS
    R1 --> HS
```

---

## 技術スタック

| カテゴリ | 技術 |
|---|---|
| Webフレームワーク | Flask 3.1.0 + Gunicorn 23.0.0 |
| LLM | Z.ai GLM-4.7-Flash |
| RAGフレームワーク | LangChain（BaseRetriever互換の SnapshotRetriever） |
| データ | data/snapshot.json（リポジトリに同梱。外部DBなし） |
| Embedding | OpenAI text-embedding-3-small |
| ペルソナ・インタビュアー | OpenAI gpt-4o-mini |
| デプロイ | Render（render.yaml は plan: free） |
| コーディングエージェント | Kilo Code × Z.ai BYOK |

---

## セットアップ

### 前提条件

- Python 3.11+
- Z.ai APIキー（[Z.ai](https://z.ai)）
- OpenAI APIキー（Embedding + ペルソナ生成・$5チャージで数年分）

### インストール

```bash
# リポジトリをクローン
git clone https://github.com/hiroAkikoDy/hiroAkikoDy-watercress_cheff_ai.git
cd hiroAkikoDy-watercress_cheff_ai

# 仮想環境を作成
python -m venv venv
.\venv\Scripts\activate  # Windows
source venv/bin/activate  # Mac/Linux

# パッケージをインストール
pip install -r requirements.txt
```

### 環境変数の設定

`.env` ファイルをプロジェクトルートに作成：

```env
ZAI_API_KEY=あなたのZ.aiAPIキー
OPENAI_API_KEY=sk-xxxxxxxxxxxxxxxx
SECRET_KEY=任意のランダム文字列
```

> ⚠️ `.env` は絶対にGitにコミットしないでください

### 環境変数一覧

| 変数名 | 必須 | デフォルト | 用途 |
|---|---|---|---|
| `ZAI_API_KEY` | ✅ | - | Z.ai GLM-4.7-Flash APIキー |
| `OPENAI_API_KEY` | ✅ | - | OpenAI APIキー（Embedding + ペルソナ生成） |
| `SECRET_KEY` | ✅ | - | Flask セッション暗号化キー |
| `LLM_TIMEOUT` | 任意 | `120` | LLM API タイムアウト（秒） |
| `LLM_MAX_TOKENS` | 任意 | `4096` | LLM 最大トークン数 |
| `LLM_MAX_RETRIES` | 任意 | `4` | LLM リトライ回数 |
| `LLM_MODEL` | 任意 | `GLM-4.7-Flash` | LLM モデル名 |
| `RETRIEVER_K` | 任意 | `3` | RAG 検索件数 |
| `SNAPSHOT_PATH` | 任意 | `data/snapshot.json` | スナップショットの場所 |
| `SNAPSHOT_MIN_CHUNKS` | 任意 | `190` | スナップショットに必要な最低件数（足りなければ起動を止める） |
| `EMBEDDING_MODEL` | 任意 | `text-embedding-3-small` | Embeddingモデル（スナップショットと一致しないと起動を止める） |
| `EMBEDDING_TIMEOUT` | 任意 | `10` | 質問のEmbeddingのタイムアウト（秒）。失敗時はキーワード検索だけで応答 |
| `ALLERGY_WAIT_SECONDS` | 任意 | `30` | レポート生成がアレルギーの回答を待つ最大秒数 |

### アプリの起動

```bash
flask --app wsgi run --port 5000
# http://localhost:5000 を開く
```

> 本番（Render）は `gunicorn wsgi:app ... --workers 1`（render.yaml）。
> `python wsgi.py` では起動しません（wsgi.py は gunicorn・flask から読み込まれる入口だけを持つ）。

### テスト

```bash
pytest -q
```

---

## データの更新（運用者向け）

料理データや Tool Selector の辞書を変えたら、次の順でスナップショットを作り直してデプロイします。

```bash
# 1. Notion の生データ（Git管理外）から元データを作る（190件未満なら止まる）
python scripts/parse_notion_blocks.py --input ../langchain_study/notion_blocks --output data/source/dishes.json

# 2. 辞書を変える場合は data/source/dictionary.json を編集する（INV_10）

# 3. スナップショットを作る（OpenAI の Embedding を使う。.env に OPENAI_API_KEY が必要）
#    検証に通らなければ書き出さない。秘密情報らしき文字列が入っていても止まる
python scripts/build_snapshot.py

# 4. テストを通して push（main への push で Render が自動デプロイ）
pytest -q
git add data/ && git commit -m "data: スナップショット更新" && git push
```

### 自己進化グラフ（ローカル道具）

Neo4j を使う自己進化グラフ（agents/・レビュー画面）は本番では動かしません。
使い方は [local_tools/README.md](local_tools/README.md) を参照してください。

---

## ファイル構成

```
hiroAkikoDy-watercress_cheff_ai/
├── wsgi.py                        # gunicorn・flask の入口
├── app/                           # Flaskアプリ本体
│   ├── __init__.py                # アプリ生成・起動時にスナップショットを読み込む
│   ├── rag.py                     # RAGチェーン・TYPE_1の絞り込み
│   ├── snapshot.py                # スナップショットの読み込み・ハイブリッド検索
│   ├── errors.py                  # 利用者向けの日本語エラー文
│   ├── cache.py                   # レポートの状態・インタビュー回答
│   └── routes/                    # chat.py・report.py
├── tool_selector.py               # Tool Selector（TYPE_0/TYPE_1/TYPE_3分類）
├── dialog_engine.py               # TYPE_3対話エンジン
├── persona_engine.py              # マルチペルソナ生成
├── interviewer_engine.py          # インタビュアーAI
├── templates/
│   └── index.html                 # BtoC向けチャットUI
├── data/
│   ├── source/                    # dishes.json・dictionary.json（元データ）
│   └── snapshot.json              # 生成物（料理・ベクトル・辞書）
├── requirements.txt               # 本番の依存パッケージ
├── requirements-local.txt         # ローカル道具の依存（neo4j など）
├── render.yaml                    # Renderデプロイ設定
├── scripts/
│   ├── parse_notion_blocks.py     # Notion生データ → dishes.json
│   ├── build_snapshot.py          # dishes.json＋dictionary.json → snapshot.json
│   ├── init_evolution_schema.cypher  # 自己進化グラフ用スキーマ（ローカル道具）
│   ├── run_cypher.py                 # Cypherファイル実行（ローカル道具）
│   └── verify_evolution_schema.py    # スキーマ確認（ローカル道具）
├── local_tools/                   # ローカル道具（レビュー画面など）
├── agents/                        # 自己進化グラフのエージェント（ローカル道具）
├── tests/                         # pytest
├── specs/                         # requirements.md・design.md・tasks.md
├── SECURITY.md                    # 脆弱性報告ポリシー
├── AGENTS.md                      # Kilo Code用プロジェクト説明書
├── docs/
│   └── screenshots/               # スクリーンショット
├── work_reports/                  # 作業レポート
└── langchain_study/               # 学習・実験スクリプト（Neo4j を使う）
    ├── langchain_neo4j_setup.py   # クレソンデータ投入
    ├── langchain_neo4j_search.py  # ベクトル検索
    ├── langchain_neo4j_rag.py     # RAGチェーン
    ├── langchain_text2cypher.py   # Text2Cypher
    └── notion_to_neo4j.py         # Notion→Neo4j連携
```

---

## 開発の記録（Zennブログシリーズ）

農家エンジニアがゼロからAIチャットボットを公開するまでの全記録です。

| 弾 | タイトル | 内容 |
|---|---|---|
| Vol.1 | [参考書のサンプルコードをZ.aiで動かした](https://zenn.dev/hiroakikody/articles/e6ed27a649fcec) | Z.ai GLM-4.7-Flash × OpenAI互換API |
| Vol.2 | [熊本のクレソン農家がAIチャットボットを作った](https://zenn.dev/hiroakikody/articles/ed0332b4c0f292) | Systemプロンプトのカスタマイズ・Flask化 |
| Vol.3 | [LLMのAPIを「概念と構造」で理解する](https://zenn.dev/hiroakikody/articles/0de29fff1522f5) | temperature・RAG・Session・10問クイズ |
| Vol.4 | [Claude Code×Render デプロイ5時間の記録](https://zenn.dev/hiroakikody/articles/73047160d069b8) | GLM-4.7推論モードエラー・Gunicornの罠 |
| Vol.5 | [Neo4j × LangChain × Z.aiでRAGを作った](https://zenn.dev/hiroakikody/articles/d553384e195f0b) | Graph RAG・Hybrid Search・keepalive |
| Vol.6 | 執筆中 | Phase 4 マルチペルソナ×対話型絞り込み |

---

## 実装上の重要な知見

本プロジェクトで発見したZ.ai固有の挙動などです。

### GLM-4.7の推論モード対策

```python
# GLM-4.7はデフォルトで推論モード（thinking mode）が有効
# reasoning_contentが先にトークンを消費するため
# max_tokens=4096以上が必須

response = client.chat.completions.create(
    model="GLM-4.7-Flash",
    messages=messages,
    max_tokens=4096  # これがないと0バイトになる
)

# contentが空のときのフォールバック
answer = (
    response.choices[0].message.content
    or getattr(response.choices[0].message, 'reasoning_content', None)
)
```

### 部品は「関数経由」で取る（値の from-import に注意）

```python
# NG：import した瞬間の値（初期化前の None）を写し取るだけ → 後で初期化しても None のまま
from app.rag import retriever

# OK：使うたびに関数で取る
from app import rag
docs = rag.get_retriever().invoke(question)
```

### 外部DBが消えても止まらない構成

2026-12-21、休止中の Neo4j Aura Free が削除され、再接続を繰り返す処理がメモリを使い続けて
Render が1日1回落ちるようになりました。データが数百件規模なら、ベクトルごと1ファイルに同梱して
起動時に読む方が単純で壊れにくい、という判断でスナップショット方式に移行しました
（Neo4j 時代の知見は local_tools/README.md に残しています）。

---

## ロードマップ

```
✅ Phase 1:  Flask + Z.ai → Renderデプロイ
✅ Phase 2:  Neo4j RAG + Hybrid Search → BtoC版本番公開（2026-12-24 スナップショットRAGへ移行）
✅ Phase 3:  Tool Selector（3ツール自動選択）
✅ Phase 4:  マルチペルソナ × 対話型絞り込み + 非同期レポート
⏳ Phase 5:  半自動営業ツール化
```

> Phase 2の番号欠番について：当初Phase 2はGraph RAGの実験フェーズでした。
> Phase 1（Flask基盤）→ Phase 2（RAG実験）→ Phase 3（Tool Selector）→ Phase 4（対話型）と進行しました。
> 番号を詰めず、実験の軌跡を残すために欠番のままとしています。

---

## 関連ドキュメント

- [AGENTS.md](AGENTS.md) — 不変条件（INV_1〜INV_19）・技術スタック・コーディング規約
- [SECURITY.md](SECURITY.md) — 脆弱性報告ポリシー
- [docs/screenshots/](docs/screenshots/) — スクリーンショット
- [work_reports/](work_reports/) — 作業レポート

---

## 開発環境

本プロジェクトは以下のAI駆動開発ツールで構築されています：

- **Kilo Code**（VSCode拡張）× **Z.ai GLM-4.7 BYOK**
- コミットメッセージに `Co-Authored-By: Kilo Code` を記録

---

## ライセンス

MIT License — 詳細は [LICENSE](LICENSE) を参照してください。

自由に使用・改変・再配布できます。
著作権表示と免責事項の保持をお願いします。

---

## 作者

**古閑 弘晃（こが ひろあき）**
ナナカファーム（熊本県）クレソン農家 × 大学院生

- 🌿 農場サイト：[nanaka-farm.com](https://nanaka-farm.com)
- 📝 Zenn：[@hiroakikody](https://zenn.dev/hiroakikody)
- 🤖 デモアプリ：[クレソン料理AI](https://hiroakikody-watercress-cheff-ai.onrender.com)

> 「農家がAIを使いこなせる時代を、実装で証明する」
