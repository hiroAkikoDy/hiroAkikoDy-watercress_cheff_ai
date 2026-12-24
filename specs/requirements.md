# requirements.md
プロジェクト名：クレソンAI スナップショットRAG化＋主要バグ修正
作成日：2026-12-24
セキュリティ分類：A
起点：バグ/INCIDENT-20261221-aura-deleted/採用
関連：docs/incident_20261221_aura_deleted/PLAN.md（変更履歴 2026-12-24）

---

## 背景

- Neo4j Aura Free のDBが削除され、本番は停止中（Render Suspend）。
- keepaliveが失敗する再初期化を繰り返し、メモリリークで毎日OOMになっていた。
- 本番でのNeo4jの使い方は「表検索＋1hopのrerank」だけで、GraphRAGの実体はなかった（2026-12-24 レビューでgrep確認）。
- レビューで、本番の主要経路に4件のバグが見つかった（①/chat フォールバックが常に失敗、②元の質問を破棄、③アレルギーがレポートに未反映、⑦エラー内容の露出）。

## スコープ

| 含む | 含まない（後続の仕様） |
|---|---|
| 検索をスナップショット方式（同梱ファイル＋プロセス内検索）へ置換 | 自由質問にLLMがストリーミングで答える「普通のチャット」化 |
| keepalive・Neo4j・spaCyを本番から外す | SSE受信処理（index.html）の修正 |
| 自己進化グラフ（agents/・review・rerank）をローカル道具に格下げ | flask-limiterによるレート制限の導入 |
| バグ①②③⑦の修正 | INV_13（MC役の不在）とドキュメント食い違いの解消 |
| 関係する不変条件（INV）の改正案 | CI赤の原因調査（ただし本件の完了判定のため、最初に切り分ける） |

## ペルソナ

### 主ペルソナ：個人客
- 名前：クレソンを手に取ったお客さん（BtoC）
- 技術レベル：スマホでWebページを開いて文字を打てる。AIの知識は不要
- 利用場面：スーパーや直売所で「今夜どう使うか」を調べる／買った直後に献立を考える／余ったクレソンの使い切りを考える

### 副ペルソナ：運用者
- 名前：古閑 弘晃（ナナカファーム）
- 技術レベル：Python・Git・Renderの基本操作ができる。農作業の合間に短時間で作業する
- 利用場面：料理データや辞書を更新し、スナップショットを作り直してデプロイする

---

## ユースケース

### UC1：自由な質問から料理の提案を受け取る（主要）
アクター：個人客
事前条件：アプリにアクセスできる
基本フロー：
  1. 客が「すき焼きで余ったクレソンどうしよう」と入力する
  2. Tool Selectorが分類する（TYPE_0／TYPE_1／TYPE_3のどれか1つ）
  3. TYPE_3の場合、最大3往復で条件（人数・ジャンル・用途）を集める
  4. **最初の質問の内容**と集めた条件を合わせて、スナップショットから関連料理を検索する
  5. 検索結果を根拠にレポートが生成され、出典つきで表示される
例外フロー：
  3a. 客が条件の質問に答えなくても、3往復目で検索とレポート生成に進む（INV_12）
  4a. Embedding API（OpenAI）が使えない → キーワード検索だけで結果を返す（止まらない）
  5a. レポート生成のLLMが失敗 → 日本語の失敗メッセージを表示する（内部エラー文は出さない）

### UC2：挨拶・定番の質問に即答を受け取る
アクター：個人客
事前条件：アプリにアクセスできる
基本フロー：
  1. 客が「こんにちは」「保存方法は？」などを入力する
  2. TYPE_0と判定され、LLMを使わず定型文を即座に返す（INV_8）
  3. 「韓国」「鍋」などのキーワードがあればTYPE_1と判定され、該当する料理を一覧で返す
例外フロー：
  3a. TYPE_1で該当する料理が0件 → TYPE_3（UC1の3以降）に進む

### UC3：アレルギーを伝えてレポートに反映してもらう
アクター：個人客
事前条件：UC1でレポート生成に進んだ
基本フロー：
  1. インタビュアーが「アレルギーや苦手な食材はありますか？」と聞く
  2. 客が「卵」と答える
  3. **レポートの提案内容に「卵を避ける」が反映される**
例外フロー：
  2a. 客が答えない、または「なし」と答える → 制約なしでレポートを出す
  2b. 締切（30秒）を過ぎてから答えた → レポートに「アレルギー情報は反映されていません」と明記する

### UC4：フォールバック経路で回答を受け取る
アクター：個人客
事前条件：/chat_stream が失敗した
基本フロー：
  1. 画面が自動で /chat に切り替える
  2. /chat が検索結果を根拠に回答を返す（現在は常に500になっている：バグ①）

### UC5：料理データ・辞書を更新して反映する
アクター：運用者
事前条件：notion_blocks（料理データ）と辞書の元データが手元にある。OpenAIのAPIキーがある
基本フロー：
  1. 運用者が生成スクリプトを1コマンドで実行する
  2. スクリプトが本文・Embedding・メタデータ・辞書を1つのスナップショットファイルに書き出す
  3. スクリプトが件数と形式を検証し、結果を表示する
  4. 運用者がコミットしてpushすると、Renderが自動でデプロイする
例外フロー：
  2a. Embedding APIが失敗 → ファイルを書き出さない（中途半端なファイルを残さない）
  3a. 検証に失敗（件数不足・次元の不一致など）→ 終了コード非0で止まる

---

## KAOSゴール

```
G0: Achieve[クレソンを手に取った個人客が、止まらないアプリで料理法を見つけられる]
├── G1: Achieve[回答は同梱データに根拠を持つ]
│   ├── G1.1: Achieve[190件以上の料理がスナップショットに含まれる]
│   ├── G1.2: Achieve[ハイブリッド検索（ベクトル＋キーワード）で関連料理を返す]
│   └── G1.3: Achieve[最初の質問の意図が検索とレポートに反映される]        ← バグ②
├── G2: Achieve[外部DBに依存せずに稼働する]
│   ├── G2.1: Achieve[起動時にスナップショットを1回だけ読み込む]
│   └── G2.2: Achieve[keepalive・再接続処理を持たない]
├── G3: Achieve[安全な提案をする]
│   └── G3.1: Achieve[伝えられたアレルギー・苦手食材がレポートに反映される]  ← バグ③
├── G4: Achieve[障害時も日本語で応答し続ける]
│   ├── G4.1: Achieve[/chat フォールバックが機能する]                       ← バグ①
│   ├── G4.2: Achieve[Embedding API障害時はキーワード検索で応答する]
│   └── G4.3: Achieve[内部エラー文を利用者に見せない]                       ← バグ⑦
├── G5: Achieve[運用者がデータを1コマンドで更新できる]
│   └── G5.1: Achieve[生成スクリプトが検証に通らないファイルを出力しない]
├── Avoid[メモリ使用量が時間とともに増え続ける]
├── Avoid[本番で応答が0バイトになる]
└── Avoid[スナップショットに秘密情報が含まれる]

Assumption[OpenAI Embedding APIは概ね利用できる（障害時はG4.2で縮退）]
Assumption[料理データは数百件規模にとどまる（数千件を超えたらSQLite等を再評価）]
Assumption[料理データ・辞書は公開してよい情報である（分類A）]
```

---

## 受け入れ基準（Alloyのassert）

```alloy
-- 状態：検索要求ごとに、使える検索手段と応答の種類を持つ
abstract sig Backend {}
one sig Snapshot extends Backend {}

sig Request {
  embeddingOK : one Bool,          -- Embedding APIが使えるか
  usedVector  : one Bool,
  usedKeyword : one Bool,
  response    : one Response,
  originalQ   : one Question,
  ragQuery    : one Query
}
abstract sig Response {}
one sig Answer, JapaneseError extends Response {}

assert SystemOK {
  -- 正常時：ベクトルとキーワードの両方で検索し、回答を返す
  all r: Request | r.embeddingOK = True implies
      (r.usedVector = True and r.usedKeyword = True and r.response = Answer)
  -- 最初の質問が検索クエリに含まれる（G1.3）
  all r: Request | r.originalQ in r.ragQuery.parts
  -- 外部DBへの接続は存在しない（G2）
  no ExternalDBConnection
}

assert GracefulDegradation {
  -- Embedding障害時：キーワードだけで回答する（G4.2）
  all r: Request | r.embeddingOK = False implies
      (r.usedVector = False and r.usedKeyword = True and r.response = Answer)
  -- どの障害でも、応答は「回答」か「日本語エラー」のどちらか（0バイト・内部エラー文なし）
  all r: Request | r.response in Answer + JapaneseError
}

assert AllergyRespected {
  -- 締切までに伝えられたアレルギーは必ずレポートの制約に入る（G3.1）
  all s: Session | (s.allergy != None and s.allergyAt <= s.deadline)
      implies s.allergy in s.report.constraints
  -- 締切後なら、反映していないことをレポートに明記する
  all s: Session | (s.allergy != None and s.allergyAt > s.deadline)
      implies NotReflectedNotice in s.report.notices
}

assert NoMemoryGrowth {
  -- 検索部品の初期化は起動時の1回だけ（G2.1、Avoid[メモリ増加]）
  #InitEvent = 1
}
```

具体的な確認方法（pytest化する）：
- AC1：スナップショットに料理が190件以上あり、全件の本文・ベクトル（次元が一致）・メタデータがそろう
- AC2：Embeddingをモックで失敗させても、検索がキーワードの結果を返す
- AC3：「すき焼き」を含む最初の質問のあと条件を3つ集めると、検索クエリに「すき焼き」が含まれる
- AC4：インタビューで締切内に「卵」と答えると、レポート生成に渡る条件に「卵」が含まれる。締切後なら「反映されていません」の注記が付く
- AC5：/chat が検索結果つきで200を返す（RAG初期化済みの状態で）
- AC6：例外発生時、応答本文に例外メッセージ（`str(e)`）が含まれない
- AC7：本番コード（app/・tool_selector.py・wsgi.py）が `neo4j`・`spacy`・`langchain_neo4j` をimportしない（全文検索で確認：第7条）
- AC8：検索の初期化を100回呼んでも、スナップショットの読み込みは1回だけ
- AC9：既存テストのうち、削除するNeo4j依存部分以外は通過する（テストを弱めない：憲法違反A）

---

## 不変条件（INV）の改正案（条例改正：変更箇所ごとに承認が必要）

| INV | 現行 | 改正案 | 理由 |
|---|---|---|---|
| INV_2 | database = NEO4J_USERNAME | **廃止**（ローカル道具の注意書きとしてAGENTS.mdに残す） | 本番からNeo4jを外すため |
| INV_4 | gunicorn --workers 1（Neo4jVectorの初期化が理由） | **維持**。理由を「スナップショットとレポートキャッシュをプロセス内に持つため」に変更 | workerごとにメモリとキャッシュが分かれるため |
| INV_5 | keepaliveはモジュールレベルで起動 | **廃止** | keepalive自体を外すため |
| INV_10 | 辞書はNeo4jのQueryPatternノードで管理 | **改正**：「辞書はスナップショット（データファイル）で管理し、Pythonコードにハードコードしない。更新はデータの再生成とデプロイで行う」 | コードとデータの分離という意図は維持する |
| INV_14 | TYPE_2は廃止しTYPE_3に統合 | **維持**。コード上の`"TYPE_2"`の戻り値を`"TYPE_3"`にそろえる | 実装と条例の食い違いの解消 |
| INV_17 | インタビュアーはレポート生成中に最大2問 | **要検討**（design.mdで決定）：アレルギーを反映させるには、①回答を待ってから生成を始める、②アレルギーだけTYPE_3の問診に移す、などで条例の変更が必要になる可能性がある | バグ③の解決方法による |

---

## 変更履歴
| 日付 | 発見フェーズ | 変更内容 | 理由 |
|---|---|---|---|
| 2026-12-24 | 初版 | 作成 | /spec:feature Step 1 |
| 2026-12-24 | design（Step 2） | 【2026-12-24 古閑承認済み】受け入れ基準 `AllergyRespected` を「締切（30秒）までに伝えられたアレルギーは必ず反映／締切後なら未反映を明記」に精密化。UC3の例外フローに「2b. 締切後に回答 → 未反映をレポートに明記」を追加 | design.md §3 案A（締切つきで待つ）では締切後の回答を反映できないため |
| 2026-12-24 | design（Step 2） | 【情報】バグ⑩（TYPE_1で0件のとき500）を発見。UC2の例外フロー3aの実現に必要なので、スコープに含める（要件の文言は変更なし） | design.md §2 |
