# インシデント対応プラン：Neo4j Aura削除 → Renderメモリ超過（2026-12-21）

作成日：2026-12-21 ／ 対象：hiroAkikoDy-watercress_cheff_ai ／ セキュリティ分類：A
起点：バグ/INCIDENT-20261221-aura-deleted/採用（人間承認待ち）

> 手作業の手順は [RUNBOOK.md](RUNBOOK.md) を参照。本書は「何が起きて、何をなぜ行うか」の計画書。

---

## 1. 事象と根拠

| 時期 | 事実 | 根拠 |
|---|---|---|
| 〜2026-12 | Aura Free「Instance01」が一時停止 → 内容が**削除**された | Neo4jからの通知メール |
| 2026-12-14〜 | Renderが約1日おきに `Instance failed`（メモリ上限512MB超過で自動再起動） | Render Events / Metrics（7日分） |
| 継続中 | 約270秒ごとに `Neo4j db が未初期化、初期化を試みます` → `Could not connect to Neo4j database` | Renderログ（12/20 22:55〜） |

ログに見えた `/.env*` へのスキャンはすべて404（秘密情報の漏えいなし）。対応不要。

## 2. 原因

- **直接原因**：Aura上のDBが消えた（接続不能）。
- **メモリ増加の原因（コードからの推定。Renderメトリクスの形と整合）**：
  - [app/keepalive.py](../../app/keepalive.py) が、`db` が未初期化のとき約270秒ごとに `initialize_rag_system()` を呼ぶ。
  - [app/rag.py](../../app/rag.py) の `initialize_rag_system()` は、呼ばれるたびに `OpenAIEmbeddings()` / `Neo4jVector`（Neo4jドライバ）/ `ChatOpenAI` を新規生成する。失敗時に作成済みのドライバ・クライアントを閉じない。
  - 1日約320回 × 数MBの未解放 → 約1日で512MBに達する。
  - リクエスト経路の `ensure_rag_system_initialized()` も、`rag_chain is None` の間は毎回同じ初期化を行う。
- **設計上の穴**：「DBが恒久的に無い」状態を想定した縮退動作（クールダウン・資源の解放・利用者向けメッセージ）が無い。

## 3. 判例の照会（憲法第6条）

- 判例：work_reports/WORK_REPORT_20260516_1930 では、Auraの一時停止に対し「Resume操作＋keepalive自動再接続」で復旧した。今回は**削除**なのでResumeは使えない。→ 却下（前提が違う）。
- 判例：WORK_REPORT_20260503_1706 では、keepalive＋`initialize_rag_system()`の自動再接続で接続切れに対応した。今回は「恒久的な不通」を想定外としていた弱点が露見。→ 部分採用（再接続は残し、上限・解放を追加）。
- 学説（未検証）：190件規模ならSQLite（FTS5）＋numpyでも検索は成立する。→ 本件では**採用しない**（理由は §6）。
- 不在の主張の根拠（第7条）：「keepaliveが失敗時にドライバをcloseしている箇所は無い」は `Grep "close()" app/` で確認すること（実装タスクの最初の作業に含める）。

## 4. 方針（2段構え）

| Step | 内容 | 担当 | 効果 |
|---|---|---|---|
| **A. 復旧** | 新しいAura Freeを作成 → Renderの環境変数を差し替え → データ再投入 | 古閑（手作業、RUNBOOK） | サービス復旧。初期化が成功するのでリークも止まる |
| **B. 再発防止** | 縮退動作の実装（Task.md §5） | Kilo Code（/spec:bug、フルパス） | DBが再び消えても落ちない |
| C. 別途検討 | SQLite等への移行 | 保留（別Issue） | — |

AがBに先行する理由：Bを先に作ってもDBが無ければサービスは復旧しない。Aだけで事象は止まる。Bは再発防止であり急がない。

任意の暫定措置：夕方までRenderの再起動を避けたい場合、Renderダッシュボードの Settings → **Suspend Service**（再開は Resume）。DBが無い間はどのみち回答できない。

## 5. Step B：Kilo Code向け Task.md（/spec:bug 承認後に委任）

```
タスク名：DB不通時の縮退動作（リーク停止・クールダウン・日本語メッセージ）
種別：バグ修正（Red/Green TDD。憲法第1条）
セキュリティ分類：A（秘密情報のハードコード禁止、入力検証は既存どおり）
ベース：最新の origin/main に追従してから着手（ローカルmainは遅れている）

[Task boundary：変更してよいファイル]
  app/rag.py / app/keepalive.py / app/routes/chat.py（必要最小限） / tests/（新規テスト追加）
  ※ 上記以外は変更しない。ライブラリ追加なし。INV_1〜18は変更しない。

[要件]
 R1. initialize_rag_system() は失敗時に、その呼び出しで作成した
     Neo4jドライバ等を必ず close() する（部分的に作ったものも含む）。
 R2. OpenAIEmbeddings / ChatOpenAI は初期化のたびに作らず、モジュールで再利用する
     （遅延生成＋1回のみ）。
 R3. 初期化失敗後はクールダウンを設ける（既定60秒、環境変数 RAG_INIT_COOLDOWN で変更可）。
     クールダウン中は再初期化を試みず、即座に False を返す。
 R4. keepaliveは db が None の間、再試行間隔を指数的に延ばす
     （例：270秒 → 最大30分）。成功したら通常の270秒に戻す。
 R5. /chat・/chat_stream はRAG未初期化のとき、日本語メッセージを返す
     （例：「現在データベースを準備中です。しばらくしてからお試しください🙏」。HTTP 503）。
     0バイト応答・未処理例外にしない（Avoid: 本番で無応答）。
 R6. INV_1（max_tokens>=2048）、INV_2（database=NEO4J_USERNAME）、INV_5（keepaliveはモジュールレベル起動）を維持。

[受け入れ基準（テスト）]
 T1. 初期化が例外で失敗するとき、作成済みドライバの close() が呼ばれる（モック）。
 T2. 失敗後クールダウン内の再呼び出しは、Neo4j接続を試行しない（呼び出し回数0）。
 T3. 100回連続で失敗させても、OpenAIEmbeddingsの生成回数が増え続けない。
 T4. DB不通時に /chat が503＋日本語メッセージを返す。
 T5. 既存テスト（tests/test_units.py）が全件通過。テストの削除・skip・閾値緩和をしない。

[完了の定義（憲法第4条）]
 - pushしてCIがグリーン（現在mainのCIは5/19以降failureのため、まず赤の原因を切り分ける）
 - Work_Reportに起点：バグ/INCIDENT-20261221-aura-deleted/採用 を記録
```

## 6. 検討して今回は採用しないもの

- **SQLite／LadybugへのDB置換**：INV_2/7/10、`tool_selector.py`、レビュー画面（StagedChange）、フライホイール（rerank）が全てNeo4jのグラフ前提。緊急対応に載せると変更が大きく、車検が通りにくい。メモリのベースラインが既に約55〜60%（512MB）で、組み込みDBを同居させる余裕も小さい。復旧後に、スナップショット同梱方式（Auraの停止・削除リスクの根本回避）を別Issueで評価する。
- **Renderのインスタンス増強**：リークを隠すだけで根本対応にならない。

## 7. リスクと確認事項

- **データ再投入元**：`langchain_study/notion_to_neo4j.py` と `langchain_study/notion_blocks/*.json`（6ファイル）は**Gitに未追跡**。紛失するとNotionから取り直しになる。RUNBOOK 0-1 で先にコミットして保全する。
- **README記載の `langchain_neo4j_setup.py` は存在しない**。実際の投入は `notion_to_neo4j.py`（`Neo4jVector.from_documents`）が行う。
- **旧データの完全再現は不明**：QueryPattern/ResponseTemplate（`setup_tool_selector.py`）、Recipe系（`setup_recipe_schema.py`）、StagedChange/フライホイール重みは、スクリプトで再作成できる範囲のみ復元できる。承認済みレシピ・重み付けの蓄積は失われた可能性が高い。→ RUNBOOK §5の検証で欠落を洗い出す。
- **Auraの停止・削除対策（要確認・未検証）**：現行の keepalive は `verify_connectivity()` のみ。Aura側が「クエリ実行」を活動とみなすなら、接続確認だけでは一時停止を防げていない可能性がある。復旧後に `RETURN 1` 等の軽いクエリへ変更する案を、Step Bのスコープ外のIssueとして起票する。
- **CIが赤**：5/19以降のmain pushが連続failure。原因は未調査。Step Bの完了判定の前提なので、実装タスクの冒頭で切り分ける。
- **認証情報の取り扱い**：新しいAuraの認証情報ファイル（`Neo4j-xxxx-Created-....txt`）はGitに入れない。Render/.envのみで管理（INV_3）。

## 8. 憲法・不変条件の遵守確認

| 項目 | 本件での扱い |
|---|---|
| 第1条（テスト先行） | Step BはRed確認後に実装 |
| 第2条（Git/Worktree） | Step Bは専用ブランチ/Worktreeで作業。mainを直接変更しない |
| 第4条（CI裏取り） | CIグリーンまで「完了」と言わない |
| 第7条（不在主張） | closeの不在は全文検索の結果を添える |
| 第10条 | 方針の採否は古閑が決定。決定自体をWork_Reportに記録 |
| INV_2 | 新Auraでも `database = os.getenv("NEO4J_USERNAME")` を維持（DB名＝ユーザー名か、新インスタンスで要確認） |

## 変更履歴
| 日付 | 発見フェーズ | 変更内容 | 理由 |
|---|---|---|---|
| 2026-12-21 | 初版 | 作成 | インシデント対応 |
| 2026-12-24 | 技術レビュー（改修方針決定） | Step A（新Aura作成・再投入）を**取りやめ**。検索データはNeo4jを外し「スナップショット方式」（190件の本文・ベクトル・辞書を1ファイルで同梱、プロセス内で検索）へ移行。自己進化グラフはローカル道具に格下げ。改修完了まで本番はRender Suspend。§6「SQLite等への移行は保留」を撤回 | 古閑の決定（第10条）。根拠：本番のNeo4j利用は表検索＋1hopのrerankのみでGraphRAGの実体がない（grep確認）、190件規模では外部DBが不要、外部DB消失リスクとkeepaliveリークを構造的に除去できる |
