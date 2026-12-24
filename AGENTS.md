# ナナカファーム クレソンAI — CLAUDE.md

このファイルはClaude Codeが毎回自動で読む「プロジェクト説明書」です。
すべての作業指示より優先されます。

---

## プロジェクト概要

熊本県産クレソンを生産するナナカファーム（古閑弘晃）が運営する、
個人客（BtoC）向けのクレソン料理アドバイザーWebアプリ。

クレソンを手に取った個人客が「今夜どう使うか」を質問できる
スナップショットRAG（料理データ・ベクトル・辞書を1ファイルに同梱）× Z.ai GLM-4.7-Flash チャットボット。
（2026-12-24：Neo4j Aura の削除障害を受け、本番は外部DBを使わない構成に移行。specs/ 参照）

---

## システム目標（KAOS形式）

```
Achieve: クレソンを手に取った個人客が料理法を見つけられる
  Achieve: 質問からTTFB 20秒以内に最初の回答文字が届く
    Achieve: GLM-4.7-Flashで推論モードなしの高速応答を実現する
  Achieve: 回答は同梱データ（data/snapshot.json）に根拠を持つ
    Achieve: Hybrid Search（ベクトル+キーワード）で関連料理を検索する
    Achieve: 出典ドキュメントをUIに表示して根拠を明示する
  Achieve: 190品超の世界のクレソン料理知識を提供できる
    Achieve: スナップショットに料理が190件以上含まれる
    Achieve: Notionの料理データから1コマンドずつで再生成できる（parse→build）
  Achieve: 外部DBに依存せずに稼働する（INV_19）
    Achieve: 起動時にスナップショットを1回だけ読み込む
  Avoid: クレソン料理と無関係な回答を返す
    Avoid: ガードレール外の質問にクレソン情報を混入させる
  Avoid: 本番環境でアプリが無応答（0バイト）になる
    Avoid: GLM-4.7の推論トークンが回答トークンを枯渇させる
  Avoid: メモリ使用量が時間とともに増え続ける
  Avoid: 内部のエラー文（例外メッセージ）を利用者に見せる
```

---

## 不変条件（実装上の制約）

以下は本プロジェクトの条例である。
憲法（CLAUDE.md第1節）に優先しない。
線引きの判定基準はCLAUDE.md第4節を参照。

以下は**いかなる修正でも変えてはいけない**制約です。

```
INV_1: max_tokens >= 2048
        GLM-4.7の推論モード（thinking mode）対策。
        reasoning_contentが先にトークンを消費するため、
        1024では回答トークンが枯渇し0バイトレスポンスになる。

INV_2: 【2026-12-24 廃止】本番が外部DBに接続しなくなったため（INV_19）。
        ローカル道具で Neo4j Aura Free を使う場合の注意
        （database=NEO4J_USERNAME）は local_tools/README.md に移した。

INV_3: .envファイルは絶対にGitにpushしない
        ZAI_API_KEY, NEO4J_PASSWORD, OPENAI_API_KEY等の
        秘密情報を含む。.gitignoreに必ず記載されていること。

INV_4: gunicornは --workers 1 で起動する。
        スナップショットとレポートキャッシュをプロセス内に持つため。
        workersを増やす場合は、report_cacheを共有ストア（Redis等）へ移すこと。

INV_5: 【2026-12-24 廃止】keepaliveを撤去したため。

INV_6: GLM-4.7のcontentが空の場合のフォールバック
        response.content or getattr(response, 'reasoning_content', None)
        このパターンで空レスポンスを回避すること。

INV_7: Tool SelectorはTYPE_0・TYPE_1・TYPE_3の
        いずれか1つに質問を分類する（排他性）
        同時に複数のTypeに分類することはできない。
        Alloy検証（ExclusiveClassification）で証明済み。
        → tool_selector.als参照

INV_8: TYPE_0（挨拶・定型応答）にはRAGを適用しない
        ResponseTemplateノードからの固定文返却のみ許可する。
        Alloy検証（NoRAGForGreeting）で証明済み。
        GLM-4.7-Flashの呼び出しコストをゼロにすること。

INV_9: キーワードが検出されない質問はTYPE_3（対話）に落とす
        Tool Selectorが分類不能な質問をエラーにしてはいけない。
        Alloy検証（EmptyKeywordFallsToRAG）で証明済み。
        フォールバック経路としてTYPE_3パイプラインを維持する。

INV_10: Tool Selectorのキーワード辞書は data/source/dictionary.json で管理し、
        スナップショットに含めて配布する。
        Pythonコードにキーワードをハードコードしない。
        更新は辞書ファイルの編集→スナップショット再生成→デプロイで行う。

INV_11: TYPE_3はTYPE_0・TYPE_1に分類されない全ての質問を受け持つ
        TYPE_0・TYPE_1に確実に当てはまらないものは全てTYPE_3へ。
        「分類できない」をエラーにしない。エキスパートシステム化を避ける。
        Alloy検証（NoInfiniteDialog）で証明済み。
        → phase4_dialog.als参照

INV_12: TYPE_3の対話は基本2往復・最大3往復で完了する
        3往復目終了時点で条件が不足していても
        RAG検索＋マルチペルソナレポートを強制出力する。
        ユーザーを待たせない設計を優先する。
        Alloy検証（ForceCompleteWorks）で証明済み。

INV_13: マルチペルソナはMC→Chef→Nutritionist→MCの順で
        チャット画面内にストリーミング出力する。
        各ペルソナの発言は300字以内を目安にする。
        Alloy検証（MCLeadsAndCloses・ExpertsInMiddle）で証明済み。

INV_14: TYPE_2は廃止しTYPE_3に統合する
        従来のRAG Hybrid SearchはTYPE_3の
        条件収集完了後の内部処理として継続使用する。
        実装上の戻り値を "TYPE_3" にそろえる。

INV_15: レポート生成は非同期で実行する
         /start_reportは即座に{"status":"generating"}を返す。
         生成完了はreport_cacheにsession_idをキーとして保存する。
         ユーザーをレポート完了まで待機させない。
         Alloy検証（ReportEventuallyDone）で証明済み。
         → phase4b_async.als参照

INV_16: レポートはTTFB要件の対象外とする
         最大90秒を許容する。生成中であることをUIで明示する。
         Alloy検証（ReportEventuallyDone）で証明済み。

INV_17: インタビュアーAIはレポート生成中のみ動作する
         最大2問の追加質問を行う。
         質問テーマ優先順位：
           1位: アレルギー・苦手食材（安全性）
           2位: 調理時間 or 冷蔵庫食材（実用性）
         レポート完成後は通常のTool Selector経路に戻る。
         Alloy検証（InterviewMaxTwoQuestions・InterviewStopsAfterDone）で証明済み。
         【2026-12-24 追記】アレルギーの質問は1問目とし、レポート生成は
         その回答を最大30秒待つ。締切後の回答はレポートに反映されない
         ことを明記する。

INV_18: report_cacheはsession_idをキーとして一意に管理する
         Flaskのsession["session_id"]で識別する。
         セッションリセット時にreport_cacheのエントリも削除する。
         Alloy検証（CacheSessionIdUnique）で証明済み。

INV_19: 【2026-12-24 新設】本番コード（app/・tool_selector.py・dialog_engine.py・
         persona_engine.py・interviewer_engine.py・wsgi.py）は外部DBに接続しない。
         データはスナップショットを起動時に1回だけ読み込む。
         tests/test_chat_routes.py の禁止importテストで全文検索して確認する。
```

---

## 技術スタック

```
【Webフレームワーク】
  Flask 3.1.0 + Gunicorn 23.0.0
  セッション: Flask Session（user/assistantのみ、最新10件）
  Systemプロンプト: Sessionには含めない（毎回API呼び出し時に注入）

【LLM】
  Z.ai GLM-4.7-Flash（デフォルト）
  base_url: https://api.z.ai/api/paas/v4/
  temperature: 0.7（回答生成）
  max_tokens: 4096（LLM_MAX_TOKENS。INV_1：2048以上）
  timeout: 120秒
  ペルソナ・インタビュアー: OpenAI gpt-4o-mini

【ベクトル検索・RAG】
  スナップショット: data/snapshot.json（料理190件・1536次元ベクトル・Tool Selector辞書）
  SnapshotRetriever（app/snapshot.py、LangChain BaseRetriever互換）
  ハイブリッド検索: ベクトル（コサイン類似度）＋キーワード（文字2-gram・IDF重みづけ）
    → 各点数を最大値で正規化し、大きいほうを採用
  Embedding失敗時: キーワード検索だけで応答する
  retriever: k=3（RETRIEVER_K）

【Embedding】
  OpenAI text-embedding-3-small
  ※ Z.aiではなくOpenAIのEmbeddingを使用（コスト最小）

【データ】
  本番は外部DBを使わない（INV_19）
  元データ: data/source/dishes.json（Notionから生成）・data/source/dictionary.json
  自己進化グラフ（Neo4j）はローカル道具（local_tools/README.md）

【デプロイ】
  Render（render.yaml は plan: free）
  自動デプロイ: GitHub mainブランチへのpushで起動
  起動コマンド: gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 1 --worker-class gthread --threads 4 --timeout 120
```

---

## ファイル構成

```
watercress_cheff_ai/
├── wsgi.py                   # gunicorn の入口（wsgi:app）
├── app/
│   ├── __init__.py           # Flaskアプリ生成・起動時にスナップショットを読み込む
│   ├── rag.py                # RAGチェーン・TYPE_1の絞り込み（部品は関数経由で取得）
│   ├── snapshot.py           # スナップショットの読み込み・検証・ハイブリッド検索
│   ├── errors.py             # 利用者向けの日本語エラー文
│   ├── cache.py              # レポートの状態とインタビュー回答（session_idごと）
│   └── routes/               # chat.py（/・/chat・/chat_stream）、report.py（レポート・インタビュー）
├── tool_selector.py          # TYPE_0/1/3 の分類（辞書の部分一致）
├── dialog_engine.py          # TYPE_3 の問診
├── persona_engine.py         # シェフ・栄養士のレポート
├── interviewer_engine.py     # レポート作成中のインタビュー
├── data/
│   ├── source/               # dishes.json・dictionary.json（元データ）
│   └── snapshot.json         # 生成物（scripts/build_snapshot.py）
├── scripts/                  # parse_notion_blocks.py・build_snapshot.py ほか
├── local_tools/              # ローカル道具（自己進化グラフのレビュー画面など）
├── agents/                   # 自己進化グラフのエージェント（ローカル道具）
├── templates/index.html      # BtoC向けチャットUI
├── tests/                    # pytest
├── requirements.txt          # 本番の依存
├── requirements-local.txt    # ローカル道具の依存（neo4j など）
├── render.yaml               # Renderデプロイ設定
├── .env                      # 環境変数（Gitに含めない: INV_3）
└── AGENTS.md                 # このファイル

langchain_study/              # 学習・実験用スクリプト（本番とは別。Neo4j を使う）
```

---

## 非機能要求

```
【性能】
  TTFB（最初のチャンク）: < 20秒
  LLM完了: < 30秒
  ストリーミング応答: /chat_stream エンドポイントを使用
  フォールバック: /chat_stream 失敗時は /chat にフォールバック

【可用性】
  外部DBに接続しないため、接続切れ・再接続の処理は持たない（INV_19）
  スナップショットが壊れていれば起動時に止める（fail fast）
  最大リトライ: LLM_MAX_RETRIES（render.yaml では 4。指数バックオフ）

【セキュリティ】
  本番環境: SESSION_COOKIE_SECURE=True
  SESSION_COOKIE_HTTPONLY=True
  SESSION_COOKIE_SAMESITE=Lax
  環境変数: Renderのダッシュボードで管理（コードに書かない）

【コスト管理】
  LLMモデル: GLM-4.7-Flash（推論モードなし・高速・安価）
  Embedding: text-embedding-3-small（$0.02/100万トークン）
  データ: リポジトリに同梱（外部DBの費用なし）
  Render: render.yaml は plan: free
```

---

## ペルソナ・ユースケース

```
ターゲット: クレソンを手に取った個人客（BtoC）
主なシーン:
  1. 購入前: スーパーでクレソンを見て「どう使うか」を調べる
  2. 購入直後: 「今夜の献立にどう合わせるか」を聞く
  3. 使い切り: 「すき焼きで余ったクレソンをどうするか」を聞く

ガードレール:
  クレソン料理に関係ない質問 →「クレソンの使い方についてお気軽にどうぞ😊」
```

---

## 開発フェーズ進捗

```
✅ Phase 1:  Flask + Z.ai ローカル動作 → Renderデプロイ
✅ Phase 3a: Neo4j RAG + Hybrid Search → BtoC版本番公開（2026-12-24 スナップショットRAGへ移行）
✅ Phase 3b: Tool Selector（3ツール自動選択）← 本番稼働中
✅ Phase 4:  マルチペルソナ × 対話型絞り込み ← 本番稼働中
🎯 Phase 4b: 非同期レポート + インタビュアーAI ← Step4 Alloy検証完了
⏳ Phase 5:  半自動営業ツール化
```

---

## スプリント計画（Sprint 3）

現在のスプリント: **2026-05-03〜**

| Issue | タイトル | 優先度 | ラベル |
|-------|---------|--------|--------|
| [#1](https://github.com/hiroAkikoDy/hiroAkikoDy-watercress_cheff_ai/issues/1) | 190品フルデータをNeo4jに投入してRAG回答精度を向上させる | 高 | `enhancement` `neo4j` |
| [#2](https://github.com/hiroAkikoDy/hiroAkikoDy-watercress_cheff_ai/issues/2) | nanaka-farm.comにクレソンAIチャットへのリンクを設置する | 中 | `enhancement` `website` |
| [#3](https://github.com/hiroAkikoDy/hiroAkikoDy-watercress_cheff_ai/issues/3) | Vol.4ブログ執筆「Claude Code×デプロイ×GLM-4.7エラー5時間の記録」 | 低 | `documentation` `blog` |

### マイルストーン
- **#1 完了条件**: Neo4j Chunkノード190件以上 + ハイブリッド検索で多様な回答
- **#2 完了条件**: nanaka-farm.comからチャットアプリへ遷移可能
- **#3 完了条件**: Zenn公開URLの取得 + 4000字以上

---

## コーディング規約

```
1. 日本語コメントを使う
2. 環境変数はos.getenv()で取得する（ハードコード禁止）
3. エラーメッセージは日本語でユーザーに表示する
4. 作業完了後はWORK_REPORT_YYYYMMDD_HHMM.mdを作成する
5. コミットメッセージはfix:/feat:/docs:のプレフィックスを使う
6. INV_1〜INV_19は変更前に必ずこのファイルを確認する
```

---

## よくあるエラーと対処法

```
【GLM-4.7のcontentが空】
  原因: 推論モードのトークン枯渇（INV_1）
  対処: max_tokens=2048以上に設定

【起動時に SnapshotError で止まる】
  原因: data/snapshot.json が壊れている、件数不足、Embeddingモデルの設定違い
  対処: python scripts/build_snapshot.py で作り直す（README「データの更新」）

【Neo4j 関連のエラー（ローカル道具のみ）】
  local_tools/README.md を参照

【UnicodeEncodeError (cp932)】
  原因: Windows環境での日本語出力
  対処: sys.stdout.reconfigure(encoding='utf-8') を追加
```

---

---

## 変更履歴

| 日付 | 発見フェーズ | 変更内容 | 理由 |
|---|---|---|---|
| 2026-12-24 | /spec:feature | INV改正（INV_2・INV_5 廃止、INV_4・INV_10・INV_14・INV_17 改正、INV_19 新設）。技術スタック・ファイル構成・非機能要求・よくあるエラーをスナップショット方式に更新 | design.md §5（古閑承認） |

*最終更新: 2026-12-24*
*担当: 古閑弘晃（ナナカファーム）*
