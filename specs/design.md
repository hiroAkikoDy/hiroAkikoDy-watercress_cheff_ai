# design.md
プロジェクト名：クレソンAI スナップショットRAG化＋主要バグ修正
作成日：2026-12-24
前フェーズ：requirements.md ✅（2026-12-24 承認）
セキュリティ分類：A

---

## 0. 設計方針（3行）

1. **データは起動時に1回だけ読む。外部DBには一切つながない**（G2、Avoid[メモリ増加]）。
2. **検索部品はLangChainの `BaseRetriever` の形に合わせる**。将来SQLite等へ差し替えるときも、検索部品の交換で済むようにする。
3. **新しい実行時依存を追加しない**。むしろ減らす（spaCy・neo4j・langchain-neo4j を本番から外す）。

---

## 1. アーキテクチャ

### 1.1 データの流れ

```
【運用者のPC（UC5）】
 notion_blocks/*.json ──(1) parse──> data/source/dishes.json ─┐
 （Git管理外・Notion生データ）       （Git管理・本文とメタデータだけ）│
                                                              ├─(2) build──> data/snapshot.json
 data/source/dictionary.json ─────────────────────────────────┘    （Git管理・ベクトル入り・検証済み）
 （Git管理・TYPE_0/TYPE_1辞書）

【Render本番】
 起動時：data/snapshot.json を1回だけ読み込む（SnapshotStore）
 質問時：Tool Selector → 検索（SnapshotRetriever）→ LLM／レポート
```

- (1) parse：Notionの生データから、料理名・本文・地域・ジャンル・区分だけを抜き出す。生データに含まれるNotionのユーザーIDやページIDは**持ち込まない**（分類A：公開してよい情報だけを同梱）。
- (2) build：本文をEmbeddingに変換し、辞書と一緒に1ファイルへ書き出す。**検証に通ったときだけ**書き出す（G5.1）。

### 1.2 コンポーネント構成

| コンポーネント | 役割 | 対応ゴール |
|---|---|---|
| **SnapshotStore** | snapshot.json を読み込み、検証し、料理一覧・ベクトル・辞書をメモリに保持する。プロセスで1回だけ生成（スレッドロック付き） | G2.1、AC8 |
| **SnapshotRetriever**（`BaseRetriever`） | ハイブリッド検索。ベクトル検索とキーワード検索を順位融合（RRF）で統合し、上位k件の `Document` を返す。Embedding失敗時はキーワードのみ | G1.2、G4.2、AC2 |
| **QueryEmbedder** | 質問文をベクトルに変換する（OpenAI、snapshotと同じモデル）。短いタイムアウトで失敗を素早く返す | G4.2 |
| **Tool Selector（改修）** | spaCyを外し、辞書キーワードの部分一致で分類。戻り値は `TYPE_0`／`TYPE_1`／`TYPE_3` | INV_7〜9、INV_14 |
| **TYPE_1検索（改修）** | Cypherをやめ、スナップショットのメタデータで絞り込む。0件ならTYPE_3へ進む | UC2、バグ⑩ |
| **rag.py（改修）** | Neo4jVectorをやめ、SnapshotRetriever＋LLMでRAGチェーンを組む。外から部品を取るときは**関数経由**（値の写し取りをしない） | バグ①、AC5 |
| **dialog_engine（改修）** | 最初の質問を保持し、検索クエリとレポートの文脈に含める | バグ②、G1.3、AC3 |
| **report／interviewer（改修）** | インタビューの回答をサーバー側に保存し、レポート生成がアレルギー回答を待って反映する（§3） | バグ③、G3.1、AC4 |
| **エラー応答（共通）** | 利用者には決まった日本語文だけを返し、詳細はログに記録する | バグ⑦、G4.3、AC6 |
| **ローカル道具** | 自己進化グラフ（agents/・レビュー画面・rerank）。本番の `app/` からは import しない | AC7 |

### 1.3 検索の仕組み（SnapshotRetriever）

```
質問文
 ├─ QueryEmbedder ─ 成功 → ベクトル順位（コサイン類似度。保存時に正規化済みなので内積で計算）
 │                └ 失敗 → ベクトル順位なし（ログにWARNING）
 └─ キーワード順位（日本語の文字2-gramの一致率。形態素解析は使わない）
        ↓
 RRF（順位融合）：score(d) = Σ 1 / (60 + rank_i(d))
        ↓
 上位 k=3 件 → Document(page_content, metadata)
```

- **文字2-gram**：「すき焼き」→「すき」「き焼」「焼き」。辞書なしで日本語の部分一致に強い。spaCyの代わりになる。
- **RRF**：ベクトルとキーワードでスコアの尺度が違っても、**順位だけ**で合成できる定番の方法（学説：Cormack et al. 2009。本プロジェクトでの効果は未検証のため、AC2・AC3と回答シナリオで確認する）。
  - **【2026-12-24 T4で変更】** 実データで検証した結果、RRFでは「すき焼き」の料理（キーワード2位・ベクトル46位）が上位3件に入らなかった。判例（旧 Neo4jVector の hybrid 検索）と同じ**「各点数を最大値で正規化し、大きいほうを採る」**合成に変更した。あわせてキーワード点数を **IDF で重みづけ**し、190件中187件に含まれる「クレソン」の2-gramが雑音にならないようにした。詳細は末尾の変更履歴。
- 計算量：190件×1536次元の内積で約29万回の掛け算。標準ライブラリの `array('f')` で行い、numpyは追加しない（目標：100ms以内。§4のNFRで計測）。

### 1.4 snapshot.json の形式

```json
{
  "schema_version": 1,
  "created_at": "2026-12-24T12:00:00+09:00",
  "embedding_model": "text-embedding-3-small",
  "dim": 1536,
  "source_sha256": "（dishes.json と dictionary.json のハッシュ）",
  "chunks": [
    {
      "id": "dish-0001",
      "text": "料理名（地域）説明文…",
      "metadata": {"dish_name": "…", "region": "…", "genre": "…", "section": "…", "season": "通年", "use_case": "…"},
      "vector_b64": "（float32を正規化してbase64化）"
    }
  ],
  "dictionary": {
    "type0": [{"pattern_id": "greeting", "keywords": ["こんにちは", "…"], "response": "…"}],
    "type1": [{"pattern_id": "use_nabe", "node_type": "use_case", "param": "鍋料理", "keywords": ["鍋", "すき焼き"]}]
  },
  "stats": {"chunk_count": 190, "type0_count": 4, "type1_count": 17}
}
```

- サイズ見込み：ベクトル部分 約1.2MB（base64で約1.6MB）＋本文。合計2〜3MB程度。
- 読み込み時の検証（SnapshotStore）：`schema_version`、`dim` と全ベクトルの長さの一致、`chunk_count >= 190`、`embedding_model` が実行時の設定と一致。**どれか1つでも失敗したら起動を止める**（fail fast。壊れたデータで黙って動かない）。
  - Renderでは新しいデプロイが起動に失敗すると、旧バージョンが動き続ける想定（**要確認**：Renderのゼロダウンタイムデプロイの挙動。現在はSuspend中なので影響は小さい）。

### 1.5 ファイル構成

```
watercress_cheff_ai/
├── app/
│   ├── __init__.py            ← 改修：keepalive起動を削除。起動時にSnapshotStoreを読み込む
│   ├── rag.py                 ← 改修：Neo4jVector→SnapshotRetriever。get_retriever()/get_chain()で取得
│   ├── snapshot.py            ← 新規：SnapshotStore・SnapshotRetriever・QueryEmbedder
│   ├── errors.py              ← 新規：利用者向け日本語エラー応答の共通関数（バグ⑦）
│   ├── cache.py               ← 改修：インタビュー回答の保存先を追加（§3）
│   ├── keepalive.py           ← 削除
│   └── routes/
│       ├── chat.py            ← 改修：バグ①②⑦⑩、TYPE_1をスナップショット検索に
│       ├── report.py          ← 改修：バグ③⑦
│       └── review.py          ← 移動 → local_tools/review.py
├── tool_selector.py           ← 改修：spaCy除去・部分一致・TYPE_3・辞書はSnapshotStoreから
├── dialog_engine.py           ← 改修：最初の質問を検索クエリに含める
├── persona_engine.py          ← 改修：元の質問とアレルギー等の制約をプロンプトに入れる
├── interviewer_engine.py      ← 改修：build_enhanced_conditionsを実際に使う
├── data/
│   ├── source/
│   │   ├── dishes.json        ← 新規：parse結果（本文・メタデータのみ）
│   │   └── dictionary.json    ← 新規：setup_tool_selector.py の辞書を移植
│   └── snapshot.json          ← 新規：生成物（ベクトル入り）
├── scripts/
│   ├── parse_notion_blocks.py ← 新規：notion_blocks → dishes.json（notion_to_neo4j.pyのparse関数を移植）
│   ├── build_snapshot.py      ← 新規：dishes.json＋dictionary.json → snapshot.json（検証・原子的な書き出し）
│   ├── run_review_local.py    ← 改修：local_tools/review.py を参照
│   └── （既存のNeo4j系スクリプト）← ローカル道具として残す
├── local_tools/
│   ├── README.md              ← 新規：ローカル道具の位置づけ・Neo4jが必要なこと・INV_2の注意
│   └── review.py              ← 移動元：app/routes/review.py
├── agents/                    ← 変更なし（ローカル道具。本番からimportしない）
├── tests/
│   ├── test_units.py          ← 改修：Neo4j/spaCy前提の部分を新設計に合わせる（弱めない）
│   ├── test_snapshot.py       ← 新規：AC1・AC2・AC8・検索性能
│   ├── test_build_snapshot.py ← 新規：検証失敗時に書き出さない・秘密情報なし
│   ├── test_chat_routes.py    ← 新規：AC3・AC5・AC6・バグ⑩
│   ├── test_report_allergy.py ← 新規：AC4
│   └── test_no_forbidden_imports.py ← 新規：AC7（本番コードの全文検索）
├── requirements.txt           ← 改修：spacy・ja_core_news_sm・neo4j・langchain-neo4j・flask-httpauth を削除
├── requirements-local.txt     ← 新規：ローカル道具用（neo4j・langchain-neo4j・flask-httpauth）
├── render.yaml                ← 改修：NEO4J_* の環境変数を削除
├── .github/workflows/ci.yml   ← 改修：banditの対象から削除ファイルを外す
└── AGENTS.md                  ← 改修：INV改正（変更履歴に記録）
```

---

## 2. バグ修正の設計

| バグ | 原因 | 修正方針 |
|---|---|---|
| ① /chat が常に500 | `from app.rag import retriever` が import 時点の `None` を写し取る | `rag.get_retriever()`・`rag.get_chain()` の**関数経由**で毎回取得する。chat.pyのモジュール先頭での値のimportを全廃 |
| ② 元の質問を破棄 | TYPE_3の1往復目の入力をどこにも保存しない | `session["original_question"]` に1往復目の入力を保存。`build_rag_query(conditions, original_question)` で検索クエリの先頭に入れる。ペルソナのプロンプトにも「お客さんの質問」として渡す |
| ③ アレルギー未反映 | 生成が先に始まり、回答はsession（Cookie）に入るだけで生成スレッドから見えない | §3 |
| ⑦ str(e)の露出 | `jsonify({"error": f"…{str(e)}"})` | `errors.user_error(kind)` で決まった日本語文だけを返す。例外は `logger.exception` でログへ。レポート失敗時の `report: str(e)` も同様に置換 |
| ⑩ TYPE_1で0件のとき500（新規発見） | 0件のとき関数が何も返さずに終わる | 0件ならTYPE_3の処理へ進む（UC2の3a）。分岐を「TYPE_0→TYPE_1（ヒットしたら返す）→それ以外は全部TYPE_3」の順にする |
| ⑪ 問診が途中で切れる（T6で発見） | 問診中の答え（例：「和食」）も Tool Selector に通すため、TYPE_1 に分類されて問診が終わる | 問診中（`dialog_turn > 0`）の入力は分類せず TYPE_3 として扱う。レポート開始時に `dialog_conditions`・`original_question` を session から消す |

---

## 3. アレルギー反映（バグ③）の設計と INV_17 の扱い

### 比較

| 案 | 内容 | 長所 | 短所 | INVへの影響 |
|---|---|---|---|---|
| **A（推奨）締切つきで待つ** | `/start_report` は即座に `generating` を返す。生成スレッドは、**アレルギー回答を最大30秒待ってから**生成を始める。回答はサーバー側の `report_cache` に保存する | 画面の流れ（インタビュー中に作成）を変えない。INV_15〜17をほぼそのまま守れる | 締切後に答えた場合は反映されない（→レポートに「アレルギー情報は反映されていません」と明記） | INV_17に「締切」を追記するだけ |
| B 問診に移す | アレルギーをTYPE_3の問診（人数・ジャンル・用途）に入れる | 確実に反映される | 問診が4往復になる（INV_12「最大3往復」に違反）か、条件を1つ減らす必要がある | INV_12・INV_17を改正 |
| C 生成後に書き直す | 生成後、アレルギーがあればLLMにもう一度「○○を使わない版」に書き直させる | 締切の問題がない | LLM呼び出しが2倍、時間も倍。書き直しが漏れる可能性 | INV_16（90秒）を圧迫 |

### 案Aの流れ

```
/start_report ──即座に {"status":"generating"} を返す（INV_15）
   └ 生成スレッド：report_cache[sid].interview を最大30秒ポーリング
        ├ アレルギー回答あり（「なし」含む）→ すぐ生成開始（制約に反映）
        └ 30秒経過 → 制約なしで生成し、冒頭に「アレルギー情報は反映されていません」と明記
/interviewer ──回答を session ではなく report_cache[sid].interview に保存（サーバー側）
```

- ペルソナのプロンプトに「次の食材は使わないこと：{allergy}」を入れる。栄養士にも同じ制約を渡す。
- 合計時間：待ち時間（最大30秒）＋生成（約30〜50秒）でINV_16の90秒以内に収まる見込み（**要実測**）。

### 要件側への手戻り（3.4 手戻りプロトコル）
案Aでは、requirements.md の `AllergyRespected` を次のように精密化する必要があります（締切後の回答は反映できないため）：

```alloy
assert AllergyRespected {
  -- 締切までに伝えられたアレルギーは必ずレポートの制約に入る
  all s: Session | (s.allergy != None and s.allergyAt <= s.deadline)
      implies s.allergy in s.report.constraints
  -- 締切後なら、反映していないことをレポートに明記する
  all s: Session | (s.allergy != None and s.allergyAt > s.deadline)
      implies NotReflectedNotice in s.report.notices
}
```

→ 2026-12-24 古閑承認済み。requirements.md の本文（UC3の2b・AllergyRespected）に反映した。

---

## 4. NFR（非機能要件）

| 要件 | 目標値 | 根拠・確認方法 |
|---|---|---|
| 検索の速さ（Embedding呼び出しを除く） | 100ms以内（190件） | UC1。`test_snapshot.py` で計測（CIの実行環境で） |
| Embedding呼び出し | タイムアウト10秒、リトライ1回 | G4.2。失敗したらキーワード検索に切り替える |
| 起動時の読み込み | 2秒以内 | G2.1。テストで計測 |
| メモリ | 起動直後の常駐が現在（約55〜60%／512MB）より下がる。時間とともに増え続けない | Avoid[メモリ増加]。デプロイ後にRenderのMetricsで**実測**（spaCy除去の効果は未検証） |
| 可用性 | 外部DBなし。OpenAI障害でも回答を返す | G2・G4 |
| レポート生成 | 90秒以内（待ち30秒を含む） | INV_16。手動の回答シナリオで実測 |
| セキュリティ | 分類A：ハードコードされた秘密情報なし、入力値の検証（既存の500字制限・CSRFを維持）、snapshotに秘密情報なし | `test_build_snapshot.py` で `sk-` 等のパターンが無いことを確認 |
| 保守性 | 検索部品は `BaseRetriever` 互換。データ更新は「parse→build→push」の3手順 | UC5 |
| 依存パッケージ | 実行時の依存を増やさない（5つ削除） | requirements.txt の差分で確認 |

---

## 5. 不変条件（INV）の改正内容（requirements.md の改正案を具体化）

| INV | 改正後の文言（案） |
|---|---|
| INV_2 | **廃止**。（local_tools/README.md に「ローカル道具でNeo4j Aura Freeを使う場合は database=NEO4J_USERNAME」と注意書きを残す） |
| INV_4 | gunicornは `--workers 1` で起動する。スナップショットとレポートキャッシュをプロセス内に持つため。workersを増やす場合は、report_cacheを共有ストア（Redis等）へ移すこと |
| INV_5 | **廃止**（keepaliveを撤去したため） |
| INV_10 | Tool Selectorのキーワード辞書は `data/source/dictionary.json` で管理し、スナップショットに含めて配布する。Pythonコードにキーワードをハードコードしない。更新は辞書ファイルの編集→スナップショット再生成→デプロイで行う |
| INV_14 | （文言は維持）実装上の戻り値を `"TYPE_3"` にそろえる |
| INV_17 | （追記）アレルギーの質問は1問目とし、レポート生成はその回答を**最大30秒**待つ。締切後の回答はレポートに反映されないことを明記する |
| INV_19（新設） | 本番コード（`app/`・`tool_selector.py`・`dialog_engine.py`・`persona_engine.py`・`interviewer_engine.py`・`wsgi.py`）は外部DBに接続しない。データはスナップショットを起動時に1回だけ読み込む |

---

## 6. Alloy完了条件

```alloy
-- 実装が満たすべき条件（requirements.md の受け入れ基準を具体化）
assert ImplementationOK {
  -- G2.1/AC8：SnapshotStoreの生成はプロセスで1回だけ
  #SnapshotLoad = 1
  -- AC1：全チャンクのベクトル長がdimと一致し、件数は190以上
  all c: Chunk | #c.vector = Snapshot.dim
  #Chunk >= 190
  -- INV_7：分類は排他的に1つ（TYPE_2は存在しない）
  all q: Question | one q.type and q.type in TYPE_0 + TYPE_1 + TYPE_3
  -- バグ⑩：TYPE_1で0件ならTYPE_3として処理される
  all q: Question | (q.type = TYPE_1 and no q.type1Hits) implies q.handledAs = TYPE_3
  -- バグ①：/chatは初期化済みなら検索結果つきで応答する
  all r: ChatRequest | Initialized implies r.status = OK
}

assert SecurityOK {
  -- 分類A：スナップショットと本番コードに秘密情報が含まれない
  no s: Secret | s in Snapshot.contents + ProductionCode.contents
  -- バグ⑦：利用者への応答に例外の内容が含まれない
  all r: Response | no (r.body & ExceptionMessage)
  -- 本番コードは外部DBのクライアントをimportしない（AC7）
  no (ProductionCode.imports & (Neo4jDriver + LangchainNeo4j + Spacy))
  -- 入力検証（既存）を維持：500字超は拒否
  all m: Message | #m.chars > 500 implies m.status = Rejected
}
```

---

## 7. 判例・学説の引用（第6条）

- 判例：docs/incident_20261221_aura_deleted/PLAN.md（2026-12-21）では「DBが恒久的に無い状態」を想定していなかったことが障害の原因だった。→ 本設計では外部DB自体をなくし、SnapshotStoreの検証失敗は起動時に止める（fail fast）。採用。
- 判例：WORK_REPORT_20260503_1643（2026-05-03）では `from_documents` で190件を投入し、検索テストで多様な結果を確認した。→ 同じ190件・同じEmbeddingモデル（text-embedding-3-small）を使い、回答の質の基準とする。採用。
- 学説（未検証）：RRF（Cormack et al. 2009）、文字n-gramによる日本語キーワード検索。→ 回答シナリオ（phase3b_scenarios_kilo.csv など）で効果を確認する。

---

## 変更履歴
| 日付 | 発見フェーズ | 変更内容 | 理由 |
|---|---|---|---|
| 2026-12-24 | 初版 | 作成 | /spec:feature Step 2 |
| 2026-12-24 | 実装（T4：実データでの確認） | §1.3 の合成方法を RRF から「正規化スコアの最大値」（旧Neo4jVectorと同じ）に変更。キーワード点数を IDF 重みづけに変更 | 実データで「すき焼きで余ったクレソン」に対し、すき焼きに触れた料理（dish-0165）がキーワード2位・ベクトル46位で、RRFでは上位3件に入らなかった。RRFは学説・未検証として採用しており、判例（WORK_REPORT_20260503_1643：旧方式で多様な結果を確認）を優先した。変更後は dish-0165 が1位。検索のみ平均約23ms（目標100ms）。古閑の全承認（2026-12-24）に基づき記録 |
| 2026-12-24 | 実装（T6） | §2 にバグ⑪（問診中の答えが Tool Selector に分類され、問診が切れる）を追加 | AC3 のシナリオ（すき焼き→人数→和食→レポート）をテストで再現したところ、「和食」で TYPE_1 の一覧が返り、レポートに進めなかった。古閑の全承認（2026-12-24）に基づき記録 |
