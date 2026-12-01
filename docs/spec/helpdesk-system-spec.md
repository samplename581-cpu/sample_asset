# Helpdesk Support システム 総合仕様書

> **2026-12-01 更新**：お客様フィードバックを受けて、判定の案（`GET /tickets/{id}/assist`）、注文情報の表示、返信の自動記録（`POST /tickets/{id}/reply`）、引き継ぎメモ（`GET /tickets/{id}/handoff-memo`）、Excel への判定・ステータスの反映とダウンロード（`/sheet/*`）を追加しました。受付番号は `Q月日-連番` 形式に変わりました。機能と根拠の一覧は [docs/fde/01_requirements.md](../fde/01_requirements.md) を参照してください。本書の画面説明は 11/24 時点のものです。

## 1. システム概要

### 目的

架空の問い合わせ窓口業務を対象とした、社内ヘルプデスク支援 Web アプリケーション。  
窓口担当社員が顧客からの問い合わせを受け付け・管理し、AI（RAG）を活用して迅速に回答案を作成できる環境を提供する。

> ⚠️ このシステムはローカル開発用（社内ネットワーク前提）です。認証機能はありません。ネットワークへ公開しないでください。

### 技術スタック

| 層 | 使用技術 |
|----|----------|
| フロントエンド | HTML / CSS / JavaScript（バンドル不要の Vanilla JS） |
| バックエンド | Python 3.14 / FastAPI |
| ベクトルDB | Chroma（ローカル保存）または NumPy（軽量モード） |
| LLM / Embedding | watsonx.ai、または動作確認用 Mock |
| データ永続化 | JSON ファイル（`data/runtime/tickets.json`） |

### ユーザー

問い合わせ窓口の**社員**（顧客向け画面ではない）

---

## 2. 画面一覧

### 2.1 Helpdesk Support（メイン画面）

**ファイル:** `frontend/index.html`、`frontend/app.js`

社員が日常業務で使うメイン画面。左右 2 ペイン構成。

| エリア | 内容 |
|--------|------|
| 左ペイン | 問い合わせチケット一覧（ステータス絞り込み・ページング対応） |
| 右ペイン | 選択チケットの詳細 / 新規問い合わせフォーム |
| ヘッダー | アプリタイトル・接続先バッジ・「FAQ 検索」リンク・「新規問い合わせ」ボタン |

### 2.2 FAQ キーワード検索

**ファイル:** `frontend/faq.html`、`frontend/faq.js`

キーワードを入力して既存 FAQ を素早く検索し、回答文をコピーできる画面。

| エリア | 内容 |
|--------|------|
| 左ペイン | キーワード入力欄 + 候補リスト（タイトル・カテゴリ表示） |
| 右ペイン | 選択した FAQ の回答文（コピーボタン付き） |

---

## 3. 機能仕様

### 3.1 チケット一覧

**API:** `GET /api/v1/tickets`

| パラメータ | 型 | 説明 |
|------------|----|------|
| `status` | string（任意） | ステータスで絞り込み |
| `category` | string（任意） | カテゴリで絞り込み |
| `assigned_team` | string（任意） | 担当チームで絞り込み |
| `limit` | int（1〜100、デフォルト 20） | 取得件数 |
| `cursor` | string（任意） | ページネーション用カーソル |

**レスポンス:** `{ items: [Ticket], next_cursor: string | null }`

### 3.2 チケット詳細

**API:** `GET /api/v1/tickets/{ticket_id}`

選択したチケットの全フィールドを取得して右ペインに表示する。  
個人情報（`customer_name`, `customer_email`, `order_number`）は**表示のみ**で、AI 検索・生成処理には渡さない。

### 3.3 新規問い合わせ登録

**API:** `POST /api/v1/tickets`

ヘッダーの「＋ 新規問い合わせ」ボタンから開くフォーム。  
社員が顧客から受け取った問い合わせ内容を入力・登録する。

| フィールド | 必須 | 説明 |
|------------|------|------|
| お名前 | ✓ | 顧客氏名（最大 100 文字） |
| メールアドレス | ✓ | 顧客メール（RFC 準拠形式） |
| 注文番号 | 任意 | 英大文字・数字・ハイフン（最大 40 文字） |
| 商品名 | 任意 | 最大 200 文字 |
| お問い合わせの種類 | ✓ | マスタ定義の allow-list から選択 |
| お問い合わせ内容 | ✓ | 最大 4,000 文字 |
| 写真の添付 | 任意 | 有無のみ記録（バイナリは保存しない） |

受付番号・作成日時・ステータスはバックエンドが自動付与する。

### 3.4 関連文書の検索（RAG 検索）

**API:** `POST /api/v1/search`

チケット詳細画面の「🔍 関連文書を検索」ボタンで実行。  
`inquiry_type`・`product_name`・`description` を結合したクエリで、ベクトル DB を検索し関連文書を最大 5 件返す。

| レスポンス項目 | 説明 |
|----------------|------|
| `title` | 文書タイトル |
| `snippet` | 関連箇所の抜粋（最大 1,000 文字） |
| `score` | コサイン類似度スコア（-1 〜 1） |
| `source` | 文書種別 |

### 3.5 AI 回答案生成

**API:** `POST /api/v1/answers/draft`

チケット詳細画面の「✏️ 回答案を作成」ボタンで実行。  
RAG 検索結果をコンテキストに、LLM（watsonx.ai または Mock）が回答の下書きを生成する。

| レスポンス項目 | 説明 |
|----------------|------|
| `draft_answer` | 回答案テキスト |
| `citations` | 参照元文書リスト |
| `classification_suggestion` | カテゴリ・緊急度などの分類案（確定値ではない） |
| `needs_human_confirmation` | 常に `true`（担当者確認必須） |

> ⚠️ 生成された回答案は AI の下書きです。必ず担当者が内容を確認してから使用してください。

### 3.6 メール返信

**API:** `POST /api/v1/tickets/{ticket_id}/reply`

チケット詳細画面の「📧 返信を送信する」ボタンで実行。
回答案テキストエリアの内容を本文として、チケットに登録された顧客メールアドレス宛にメールを送信する。

| リクエストフィールド | 必須 | 説明 |
|----------------------|------|------|
| `subject` | 任意 | 件名（デフォルト: `お問い合わせへの回答`、最大 200 文字） |
| `body` | ✓ | 本文テキスト（最大 10,000 文字） |

**レスポンス:** `{ sent: true, to: "<顧客メールアドレス>" }`

**エラー:**
- チケットに `customer_email` が未登録 → `422 Validation Error`
- SMTP 設定が未完了（`SMTP_HOST` 未設定など） → `503 Service Unavailable`
- SMTP サーバー接続・送信失敗 → `503 Service Unavailable`

**UI の動作:**

1. ボタンクリック時に confirm ダイアログで送信確認
2. 送信中はボタンを無効化
3. 成功時に「✓ メールを送信しました」を表示
4. 失敗時はエラーボックスにメッセージを表示

> ⚠️ 送信前に必ず回答文の内容を確認してください。送信後は取り消せません。

### 3.7 FAQ キーワード検索

**API:** `GET /api/v1/faq/suggest`

| パラメータ | 型 | 説明 |
|------------|----|------|
| `q` | string（1〜200 文字、必須） | 検索キーワード（スペース区切りで複数可） |
| `limit` | int（1〜50、デフォルト 20） | 最大返却件数 |

**検索ロジック:**

1. `document_type == "faq"` かつ `is_active == true` のドキュメントを対象にする
2. キーワードを `casefold()` で正規化し、`title` および `body` に部分一致検索
3. スコアリング: `title` のキーワード出現数 × 2 ＋ `body` のキーワード出現数 × 1
4. スコア降順・同スコアは `faq_id` 昇順で並べ、上位 `limit` 件を返す

**回答文の抽出:**

FAQ データの `body` フィールドは下記の3行構造で統一されている。

```
質問: …
回答: <顧客向け回答文>
窓口対応: …
```

`\n回答: ` 〜 `\n窓口対応:` の間のテキストを回答文として抽出する。  
マーカーが見つからない場合は `answer: null`・`answer_unavailable: true` を返す。

**レスポンス:** `{ items: [{ faq_id, title, answer, answer_unavailable, category }] }`

**UI の動作:**

- `answer != null` → テキストエリアとコピーボタンを表示。ボタンクリックでクリップボードにコピーされ、ラベルが「コピーしました ✓」に 2 秒間変わる
- `answer == null` → 「回答文を抽出できませんでした」と警告を表示し、コピーボタンは非表示
- キーワード未入力・0 件 → 適切なメッセージを表示

---

## 4. データ構造

### 4.1 Ticket モデル

| フィールド | 型 | 説明 |
|------------|----|------|
| `ticket_id` | string | 受付番号（例: TKT-00000001）。バックエンドが生成 |
| `title` | string | 商品名とお問い合わせ内容の先頭から自動生成 |
| `description` | string | お問い合わせ内容 |
| `status` | string | 対応ステータス |
| `customer_name` | string | 顧客氏名（Sensitive: AI処理に渡さない） |
| `customer_email` | string \| null | 顧客メールアドレス（Sensitive） |
| `order_number` | string \| null | 注文番号（Sensitive） |
| `product_name` | string \| null | 商品名 |
| `inquiry_type` | string \| null | 問い合わせ種別 |
| `category` | string \| null | カテゴリ（担当者またはAIが判定） |
| `priority` | string \| null | 緊急度 |
| `faq_id` | string \| null | 対応した FAQ 番号 |
| `resolution` | string \| null | 解決内容 |
| `has_attachment` | bool | 写真添付の有無 |
| `version` | int | 楽観的ロック用バージョン番号 |

### 4.2 FAQ ドキュメント（`data/seed/documents.json` 抜粋）

```json
{
  "document_id": "faq:FAQ-01",
  "title": "配送予定日はいつ分かりますか",
  "body": "質問: 配送予定日はいつ分かりますか\n回答: ご注文の確定後、3営業日以内に配送予定日をメールでお知らせいたします。\n窓口対応: はい",
  "document_type": "faq",
  "category": "配送関連",
  "faq_id": "FAQ-01",
  "is_active": true
}
```

現在 15 件の FAQ データが収録されている（全件 `body` のフォーマットが統一済み）。

---

## 5. バックエンド API 一覧

| メソッド | パス | 説明 |
|----------|------|------|
| `GET` | `/api/v1/health` | ヘルスチェック |
| `GET` | `/api/v1/health/providers` | LLM・Embedding の接続先情報 |
| `GET` | `/api/v1/tickets` | チケット一覧（ページネーション） |
| `POST` | `/api/v1/tickets` | チケット登録 |
| `GET` | `/api/v1/tickets/{ticket_id}` | チケット詳細 |
| `PATCH` | `/api/v1/tickets/{ticket_id}` | チケット更新 |
| `GET` | `/api/v1/masters/{name}` | マスタデータ取得（例: inquiry-types） |
| `POST` | `/api/v1/search` | RAG ベクトル検索 |
| `POST` | `/api/v1/answers/draft` | AI 回答案生成 |
| `POST` | `/api/v1/llm/generate` | LLM 直接呼び出し（開発用） |
| `POST` | `/api/v1/tickets/{ticket_id}/reply` | 顧客へメール返信 |
| `GET` | `/api/v1/faq/suggest` | FAQ キーワード候補検索 |

---

## 6. 非機能要件

| 項目 | 仕様 |
|------|------|
| セキュリティ | XSS 対策: 全 DOM 書き込みは `textContent` / `createElement` / `<textarea>.value` のみ使用。`innerHTML` は使用禁止 |
| 個人情報保護 | `customer_name`, `customer_email`, `order_number` は Embedding / ベクトルDB / LLM プロンプト / ログへ渡さない |
| 認証 | なし（社内ネットワーク前提。将来追加可能な構造） |
| ブラウザ対応 | Chrome / Firefox / Edge 最新版 |
| AI 生成の取扱い | 全生成結果に `needs_human_confirmation: true` を付与。UI に「Human Review が必要」と明示 |
| CORS | 開発環境では `localhost:5173` 等を許可。本番では明示的なオリジンのみ許可（`*` 禁止） |
| ベクトルDB | Chroma（デフォルト）または NumPy（軽量モード）をサポート |

---

## 7. 設定（`.env`）

| 環境変数 | デフォルト | 説明 |
|----------|------------|------|
| `LLM_PROVIDER` | `mock` | `mock` / `watsonx` / `openai_compatible` |
| `EMBEDDING_PROVIDER` | `mock` | `mock` / `local` / `watsonx` |
| `VECTOR_STORE_PROVIDER` | `chroma` | `chroma` / `numpy` |
| `WATSONX_URL` | — | watsonx.ai エンドポイント URL |
| `WATSONX_PROJECT_ID` | — | プロジェクト ID |
| `WATSONX_API_KEY` | — | API キー（`.env` のみ設定、Git に含めない） |
| `SEED_DATA_DIR` | `./data/seed` | FAQ・マスタの初期データ格納ディレクトリ |
| `RUNTIME_DATA_DIR` | `./data/runtime` | チケットの実行時データ格納ディレクトリ |

---

## 8. スコープ外（将来対応候補）

| 機能 | 備考 |
|------|------|
| ログイン認証・ロール制御 | 社内ネットワーク前提で現在は未実装 |
| FAQ 管理画面（追加・編集・削除） | 現在は JSON ファイルを直接編集 |
| AI によるあいまい検索・類義語対応 | 現在はシンプルな部分一致 |
| CSV / Excel インポート | 現在は既存 JSON をそのまま活用 |
| チケットステータス自動更新 | 現在は担当者が手動で PATCH |

---

## 9. ファイル構成（主要ファイル）

```
sample_asset/
├── frontend/
│   ├── index.html          メイン画面（チケット管理・AI 機能）
│   ├── app.js              メイン画面のロジック
│   ├── faq.html            FAQ キーワード検索画面
│   ├── faq.js              FAQ 検索ロジック
│   └── style.css           共通スタイル
├── backend/src/helpdesk/
│   ├── api/
│   │   ├── tickets.py      チケット CRUD API
│   │   ├── rag.py          RAG 検索・AI 回答案生成 API
│   │   ├── faq.py          FAQ キーワード検索 API
│   │   ├── health.py       ヘルスチェック API
│   │   └── masters.py      マスタデータ API
│   ├── domain/
│   │   ├── models.py       Pydantic モデル定義（Ticket, DraftAnswerResponse 等）
│   │   └── errors.py       ドメインエラー定義
│   ├── services/
│   │   ├── ticket_service.py   チケット業務ロジック
│   │   ├── rag_service.py      RAG 検索・生成ロジック
│   │   └── email_service.py    メール送信サービス（SMTP）
│   ├── adapters/           外部サービスアダプタ（LLM・Embedding・VectorStore）
│   ├── ports/              ポート定義（インターフェース）
│   ├── config.py           設定（pydantic-settings）
│   └── main.py             FastAPI アプリ起動・ミドルウェア・ルーター登録
└── data/seed/
    ├── documents.json      FAQ・分類基準・優先度ルール等の知識文書（15件のFAQ含む）
    └── tickets_app.json    初期チケットデータ
```
