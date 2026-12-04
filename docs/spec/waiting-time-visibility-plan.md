# 待ち時間の見える化機能 実装プラン

## 概要

**目標:** 問い合わせごとに「受付からの経過時間」と「初回返信の期限（due_at）」を一覧に表示し、期限が近い順に並べて、期限を超えそうな件に警告を出す。あわせて、専門部署へ引き継ぐ件には一次返信の下書きを用意し、初回返信の時刻を記録して、FRT（初回返信までの時間）と SL（1 営業日以内の返信率）を測れるようにする。

**スコープ:**

- サブタスク 1: 営業時間にもとづく期限計算（純粋関数・単体テスト）
- サブタスク 2: 初回返信の記録 API と、期限をレスポンスに追加
- サブタスク 3: 一覧画面に経過時間・期限・警告バッジを表示
- サブタスク 4: 専門部署へ引き継ぐ件の一次返信下書き API と画面
- サブタスク 5: FRT・SL 集計 API と画面上部の表示

**スコープ外（今回対象外）:**

- 実際のメール送信・受信時刻の自動取得
- 期限超過のメール・チャット通知
- 祝日の自動判定
- 初回返信の取り消し・修正画面
- 出力 Excel への期限・初回返信日時の列追加
- 専門部署側の対応完了の記録
- LLM による一次返信文の生成

**実装順序:**

```
サブタスク 1（期限計算ロジック）
    ↓
サブタスク 2（初回返信の記録 API・期限をレスポンスに追加）
    ↓
 ├─ サブタスク 3（一覧画面の表示）
 ├─ サブタスク 4（一次返信下書き）
 └─ サブタスク 5（集計 API）
```

**コードベース調査で確認した主要な既存コンテキスト:**

| 項目 | 詳細 |
|-----|------|
| Priority（緊急度）の値 | `"高"` `"中"` `"低"`（文字列。Enum なし） |
| Priority が `None` の扱い | 未判定として 1 営業日以内で計算する |
| handling_type の「引き継ぎ」値 | `"専門部署へ引き継ぎ"` |
| Ticket.version | 楽観的ロック。更新のたびに Backend が自動インクリメント |
| アトミック保存 | `_save_atomic()` → temp ファイル + `os.replace()` |
| スレッド安全 | `_lock`（`threading.RLock`）で直列化済み |
| ルーター登録場所 | `backend/src/helpdesk/main.py`（`app.include_router()`） |
| テスト実行 | `make test` / `make lint` / `make typecheck` |
| FAQ-06 の文面 | "修理・アフターサービスの担当者から 2 営業日以内にご連絡いたします。" |

---

## サブタスク 1: 営業時間にもとづく期限計算を作る

**Status:** [x] done

### Intent

受付日時（`created_at`）と緊急度（`priority`）から初回返信の期限（`due_at`）を計算し、現在時刻から期限状態を判定する純粋関数を作る。画面や API に依存しないので、単体テストで計算例をすべて確認できる。

### Expected Outcomes

1. 「期限の計算ルール」の計算例 6 件がすべて単体テストで通る
2. `HOLIDAYS` に入れた日は営業日から外れる
3. 関数の中で `datetime.now()` を呼ばない（`now` は必ず呼び出し側から渡す）

### 実装ファイル

- `backend/src/helpdesk/config.py` ← BUSINESS_START / BUSINESS_END / BUSINESS_TIMEZONE / HOLIDAYS / DEADLINE_WARNING_HOURS / HANDOFF_REPLY_BUSINESS_DAYS / SUPPORT_SIGNATURE を追加
- `.env.example` ← 上記設定項目を追記
- `backend/src/helpdesk/domain/business_calendar.py` ← 新規作成（next_business_start / add_business_time / compute_due_at / deadline_status / PRIORITY_BUSINESS_DAYS）
- `backend/tests/unit/test_business_calendar.py` ← 新規作成（18 テストケース）

---

## サブタスク 2: 初回返信の記録と、期限を API で返す

**Status:** [x] done

### Intent

チケットに `first_response_at` を持たせ、担当者が「初回返信を記録」できる API を作る。あわせて、チケットを返す既存 API（一覧・1 件取得）のレスポンスに `due_at` と `deadline_status` を付け足す。

### Expected Outcomes

1. `POST /api/v1/tickets/{ticket_id}/first-response` で `first_response_at` が保存され、`version` が 1 進む
2. 記録済みのチケットに再度 POST すると `409` を返し、最初の記録は上書きされない
3. `responded_at` が未来の時刻、または `created_at` より前の時刻なら `422` を返す
4. `GET /api/v1/tickets`（一覧・1 件取得）のレスポンスに `due_at` と `deadline_status` が含まれる
5. 新しいフィールドを持たない既存の `tickets.json` を読み込んでもエラーにならない（後方互換）
6. 初回返信を記録しても `status` は変わらない

### 実装ファイル

- `backend/src/helpdesk/domain/models.py` ← Ticket に first_response_at / first_response_type を追加、FirstResponseCreate / TicketResponse / TicketResponsePage を新規追加
- `backend/src/helpdesk/adapters/ticket_json.py` ← record_first_response() を追加
- `backend/src/helpdesk/ports/ticket_repository.py` ← record_first_response() のシグネチャを追加
- `backend/src/helpdesk/api/tickets.py` ← POST first-response エンドポイント追加、GET レスポンスを TicketResponse に変更
- `openapi/helpdesk-api.yaml` ← Ticket スキーマに first_response_at / first_response_type を追加

---

## サブタスク 3: 一覧画面に経過時間・期限・警告を表示する

**Status:** [x] done

### Intent

チケット一覧で、どの問い合わせが待たされているかが一目で分かるようにする。画面を開いたままでも 1 分ごとに更新される。

### Expected Outcomes

1. 各チケットの一覧行に「受付から ○時間○分」「期限 11/25（火）17:00」「残り ○時間○分」が表示される
2. `warning`→黄「期限間近」、`overdue`→赤「期限超過」、`responded`→灰「返信済み」バッジが付く
3. 一覧の初期ソートが「期限が近い順」。`responded` は一番下。「受付順」に切り替えられる
4. 1 分ごとに経過時間・残り時間が更新される（API を毎分呼ばない）
5. チケット詳細に「初回返信を記録」ボタン。確認ダイアログ付き。記録後は「返信済み ○/○ ○:○○」に変わる

### 実装ファイル

- `frontend/app.js` ← renderTicketItem() 拡張、loadedTickets キャッシュ、sortedTickets()、renderFirstResponseSection()、setInterval
- `frontend/index.html` ← ソート切り替えUI追加
- `frontend/style.css` ← バッジ / 時間表示のスタイル追加

---

## サブタスク 4: 専門部署へ引き継ぐ件の一次返信下書きを作る

**Status:** [x] done

### Intent

引き継ぎ対象チケットで、担当者がお客様への一次返信をすぐ送れる形で下書きを用意する。LLM は使わない。

### Expected Outcomes

1. `GET /api/v1/tickets/{ticket_id}/handoff-draft` がテンプレートに値を埋めた文面と連絡予定日を返す
2. 画面の「一次返信の下書きを作成」ボタンで、編集できるテキスト欄に下書きが表示される
3. 「コピー」ボタンで文面をクリップボードにコピーできる
4. 下書きを作っても、チケットの `status`・`first_response_at` は変わらない
5. LLM が呼ばれていない
6. ログに氏名・メールアドレス・問い合わせ内容・下書き文面が出力されない

### 実装ファイル

- `backend/src/helpdesk/domain/handoff_template.py` ← 新規作成（render_handoff_draft()）
- `backend/src/helpdesk/domain/models.py` ← HandoffDraftResponse を追加
- `backend/src/helpdesk/api/tickets.py` ← GET /handoff-draft エンドポイントを追加
- `backend/tests/unit/test_handoff_template.py` ← 新規作成（7 テストケース）
- `frontend/index.html` ← 「一次返信の下書きを作成」ボタン / handoffSection を追加
- `frontend/app.js` ← btnHandoffDraft クリックハンドラー / コピーボタン / btnGoFirstResponse を追加
- `frontend/style.css` ← .handoff-actions スタイルを追加

---

## サブタスク 5: FRT・SL の集計 API を作る

**Status:** [x] done

### Intent

導入前（FRT 約 12 時間・SL 約 60%）と比べられるよう、記録した初回返信から FRT と SL を計算して返す。役員報告の数字の元になる。

### Expected Outcomes

1. `GET /api/v1/metrics/response-time` が total / responded / frt_avg_minutes / frt_median_minutes / sl_rate / overdue_open / by_response_type を返す
2. 返信済みが 0 件のとき `frt_avg_minutes`・`frt_median_minutes`・`sl_rate` を `null` で返す
3. 画面上部に「FRT 平均 ○時間○分 / SL ○% / 期限超過 ○件」が表示される

### 実装ファイル

- `backend/src/helpdesk/domain/models.py` ← ByResponseTypeMetrics / ResponseTimeMetrics を追加
- `backend/src/helpdesk/api/metrics.py` ← 新規作成（GET /metrics/response-time）
- `backend/src/helpdesk/main.py` ← metrics_router を登録
- `backend/tests/unit/test_metrics.py` ← 新規作成（10 テストケース）
- `frontend/index.html` ← #metricsBar を追加
- `frontend/app.js` ← loadMetrics() を追加、loadTickets() 完了後に呼び出し
- `frontend/style.css` ← .metrics-bar スタイルを追加

---

## 受け入れ条件

| # | 条件 | 状態 |
|---|------|------|
| 1 | 「期限の計算ルール」の計算例 6 件で、期限が表のとおりになる | ✅ |
| 2 | `HOLIDAYS` に入れた日は営業日として数えない | ✅ |
| 3 | 期限まで 2 時間以内なら `warning`、超えたら `overdue`、初回返信を記録したら `responded` になる | ✅ |
| 4 | 緊急度を変更すると、一覧の期限が変更後の緊急度で計算し直される | ✅ |
| 5 | 初回返信を記録すると `first_response_at` が保存され、`version` が 1 進む。2 回目は 409 で、最初の記録が残る | ✅ |
| 6 | 未来の時刻、または受付より前の時刻で記録しようとすると 422 になる | ✅ |
| 7 | 初回返信を記録しても、`status` は変わらない | ✅ |
| 8 | 新しい項目を持たない既存の `tickets.json` を読み込んでも、アプリが起動し一覧が表示される | ✅ |
| 9 | 一覧の初期の並び順が「期限が近い順」で、返信済みは一番下になる | ✅ |
| 10 | 画面を開いたまま 1 分待つと、経過時間と残り時間が更新される | ✅ |
| 11 | 一次返信の下書きに、お客様名・受付番号・担当・連絡予定日が入る。担当が空欄なら「担当部署」と書かれる | ✅ |
| 12 | 下書きを作っても、チケットの内容は変わらず、LLM は呼ばれない | ✅ |
| 13 | 集計 API が、FRT の平均・中央値と SL を正しく返す。返信済みが 0 件でもエラーにならない | ✅ |
| 14 | ログに氏名・メールアドレス・問い合わせ内容・下書きの文面が出ていない | ✅ |
| 15 | `make test`、`make lint`、`make typecheck` がすべて成功する | ✅ 212 passed |
