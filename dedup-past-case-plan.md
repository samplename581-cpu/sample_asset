# Plan: past_case 重複排除による検索結果の多様化

## Top-Level Overview

**目的**  
過去の問い合わせ履歴（`document_type: "past_case"`）が大量に登録されており、同一タイトルの案件が複数ヒットして検索結果が「ほぼ同じ回答」で埋まる問題を解消する。

**スコープ**  
- `import_inquiry_history.py` の取り込み段階で、同一タイトルの `past_case` を最新チケット（受付日時が最も新しいもの）1件に絞る
- サービス層（`rag_service.py`）の重複排除ロジック（`_deduplicate_past_cases` / `_DEDUP_FETCH_FACTOR`）とその関連テストは削除してコードをシンプルにする
- ベクトルストア・インデックス・ポートへの変更は行わない
- 外部インターフェースの変更は一切なし

**根本的な問題**  
現行の Sub-Task 3（オーバーフェッチ方式：`_DEDUP_FETCH_FACTOR = 3`）はコード上は実装済みだが、実際のデータでは同一タイトルが10件以上ヒットするケースがあり、`top_k * 3 = 15` 件取得しても重複排除後に5件に満たない状況が発生している。
インデックスに同一タイトルが入らないよう上流（import段階）で保証するのが根本解決となる。

**方針**  
`import_inquiry_history.py` の `build_documents()` にタイトル重複排除ロジックを追加し、同一タイトルでは最新の1件（`updated_at` 降順で先頭、`updated_at` が null の場合は `document_id` の辞書順で末尾）だけを `documents.json` に書き出す。
サービス層の重複排除コードは不要となるため削除し、テストも合わせて整理する。

---

## Sub-Tasks

---

### Sub-Task 1: RagService に past_case 重複排除ロジックを追加する

**Status:** `[x] done`

**Intent**  
`document_type == "past_case"` の検索結果について、同一タイトルの中からスコア最高の1件だけを残す関数を追加し、`search()` と `draft_answer()` の両コードパスで呼び出す。

**Expected Outcomes**
- 同一タイトルの `past_case` が複数ヒットしても、最高スコアの1件だけが返る
- 異なるタイトルの `past_case`、および他の `document_type` は影響を受けない
- `SearchResponse.items` の順序は重複除去後もスコア降順を維持する

**Todo List**
1. `rag_service.py` に `_deduplicate_past_cases(items: list[SearchItem]) -> list[SearchItem]` 関数を追加する
   - `document_type` は `SearchItem` に含まれないため `_document_type_of(item.document_id)` で判定する
   - `past_case` は `title` をキーに dict で最高スコアを追跡し、1件だけ残す
   - `past_case` 以外のアイテムはそのまま保持
   - 返却リストはスコア降順（元の相対順序を維持する実装でよい）
2. `RagService.search()` の `items` リスト生成後に `_deduplicate_past_cases()` を適用する
3. `draft_answer()` は `self.search()` を内部で呼んでいるため、追加変更不要であることを確認する

**Relevant Context**
- 変更対象ファイル: `backend/src/helpdesk/services/rag_service.py`
- `_document_type_of()`: line 59–67（`"past_case:"` プレフィックスをハンドルしないが、`document_id.startswith("past_case:")` で直接判定済み）
- `SearchItem` モデル: `backend/src/helpdesk/domain/models.py`（`title` フィールドを持つ）
- `RagService.search()`: line 94–123
- `draft_answer()` は line 141 で `self.search()` を呼ぶため自動的に恩恵を受ける

---

### Sub-Task 2: ユニットテストを追加する

**Status:** `[x] done`

**Intent**  
新しい重複排除ロジックが正しく機能することをユニットテストで保証する。

**Expected Outcomes**
- 同一タイトルの `past_case` が複数あるとき、最高スコアの1件だけが返ることを確認するテストがパスする
- 異なるタイトルの `past_case` は両方残ることを確認するテストがパスする
- `faq` タイプは重複排除の対象外であることを確認するテストがパスする
- `make test` および `make lint` および `make typecheck` がすべてグリーン

**実装済みテスト**（`backend/tests/unit/test_rag_service.py`）
- `test_deduplicate_past_cases_keeps_highest_score`
- `test_deduplicate_past_cases_keeps_different_titles`
- `test_deduplicate_past_cases_does_not_affect_faq`
- `test_deduplicate_past_cases_empty_list`
- `test_search_deduplicates_past_cases_via_service`（エンドツーエンド）

---

### Sub-Task 3: オーバーフェッチで top_k 件を確保する（廃止 → Sub-Task 4・5 で代替）

**Status:** `[x] done`

> **注記（2026-12-01）**  
> このサブタスクのコード（`_DEDUP_FETCH_FACTOR`・`items[:top_k]`）はすでに実装済みだが、
> 実際の本番データでは同一タイトルが `top_k * 3` 件を超えてヒットするケースがあり、
> 表示件数が5件を下回る問題が継続している。  
> 根本解決として Sub-Task 4・5 でインポート段階の重複排除に切り替え、
> このサブタスクのコードとテストは Sub-Task 5 で削除する。

---

### Sub-Task 4: import_inquiry_history.py でタイトル重複を事前排除する

**Status:** `[x] done`

**Intent**
`build_documents()` にてタイトル（`title` = "商品名: 問い合わせ内容（要約）"）が重複する場合、受付日時が最も新しいチケット1件だけを `documents.json` に書き出す。除外されたチケットは `data/seed/documents_excluded.json` に蓄積保存し、後から参照できるようにする。これによりインデックスに同一タイトルが入らないことを保証し、`_DEDUP_FETCH_FACTOR` によるオーバーフェッチが不要になる。

**Expected Outcomes**
- `documents.json` に書き出される `past_case` 文書のタイトルがすべてユニークである
- 同一タイトルが複数ある場合、`updated_at`（受付日時）が最も新しいものが選ばれる
- `updated_at` が null のものは同一タイトル内で `document_id` の辞書順で最も大きいものが残る（null は最古扱い）
- `export` 実行時、除外されたチケットが `data/seed/documents_excluded.json` に書き出される
  - 既存ファイルがあれば `document_id` をキーに上書きしながら蓄積（追記型）
  - 今回除外された分だけでなく、以前の除外チケットも保持される
- `validate` コマンドは現行仕様通りファイルへの書き出しは行わない（除外チケット数のみ INFO ログに出力する）
- 除外は `ImportIssue` ではなく INFO ログで扱う（エラー扱いにしない・exit 1 にしない）
- `make test` / `make lint` / `make typecheck` がすべてグリーン

**Todo List**
1. `build_documents()` の最後（`return documents` の前）に同一タイトル重複排除ロジックを追加し、`(채택_documents, excluded_documents)` のタプルを返すよう変更する
   - `title` をキーとする辞書で、最新（`updated_at` 降順、null は最古扱い）のドキュメントを選択する
   - 採択されなかったものを `excluded_documents` リストに収集する
   - 戻り値を `(list[dict], list[dict])` のタプルに変更する
2. `export()` 関数を更新し、除外ドキュメントを `data/seed/documents_excluded.json` に追記型で保存する
   - 既存の `documents_excluded.json` を読み込み、`document_id` をキーにした辞書にする
   - 今回の除外ドキュメントで同 `document_id` のエントリを上書きする
   - 全エントリを `document_id` 昇順でソートして原子的に書き出す（`os.replace` パターン）
   - 除外件数を INFO ログに出力する
3. `run()` 関数で `build_documents()` の新しい戻り値（タプル）を受け取るよう更新する
   - `validate` コマンドでは除外件数のみ INFO ログに出力し、ファイルへの書き出しは行わない
   - `export` コマンドでは `export()` と除外ファイル書き出しの両方を実行する
4. `test_import_inquiry_history.py` に重複タイトル排除のユニットテストを追加する
   - 同一タイトルが2件ある場合に最新（`updated_at` が新しいもの）が `documents` に残ることを確認する
   - 古いほうが `excluded_documents` に含まれることを確認する
   - `updated_at` が両方 null の場合、`document_id` 辞書順で大きいほうが残ることを確認する
   - `export` 後に `documents_excluded.json` が生成されることを確認する（`tmp_runtime_dir` 相当の tmp ディレクトリを使用）
   - 2回目の `export` で既存エントリが上書き蓄積されることを確認する

**Relevant Context**
- 変更対象ファイル: `backend/scripts/import_inquiry_history.py`
- 変更対象関数: `build_documents()`（line 206–254）、`export()`（line 262–284）、`run()`（line 292–305）
- `title` の組み立て: line 229–231（`f"{product}: {summary}"` or `summary`、最大200文字）
- `updated_at` フィールド: `normalize_date_from_datetime(rec["受付日時"])` で得られる `YYYY-MM-DD` 文字列または `None`
- 除外ファイルパス: `DOCUMENTS_PATH.parent / "documents_excluded.json"`（`DOCUMENTS_PATH` と同ディレクトリ）
- 原子的書き出しパターン: `os.replace(tmp, target)`（line 279 の既存パターンを踏襲）
- テストファイル: `backend/tests/unit/test_import_inquiry_history.py`（既存のテストパターンに合わせる）

---

### Sub-Task 5: サービス層の重複排除コードを削除しテストを整理する

**Status:** `[x] done`

**Intent**  
Sub-Task 4 によりインポート段階で重複が保証されるため、`rag_service.py` の `_deduplicate_past_cases` 関数・`_DEDUP_FETCH_FACTOR` 定数・`items[:top_k]` トリムを削除し、コードをシンプルにする。対応するテストも削除または更新する。

**Expected Outcomes**
- `rag_service.py` から `_deduplicate_past_cases`・`_DEDUP_FETCH_FACTOR`・`items[:top_k]` が削除される
- `RagService.search()` は `self._store.search(top_k=top_k, ...)` で直接 `top_k` 件を取得して返す（追加フィルタなし）
- Sub-Task 1・2・3 で追加したテスト（`test_deduplicate_*`・`test_search_deduplicates_past_cases_via_service`・`test_search_returns_top_k_after_dedup`）を削除する
- `make test` / `make lint` / `make typecheck` がすべてグリーン

**Todo List**
1. `rag_service.py` から以下を削除する
   - `_DEDUP_FETCH_FACTOR: int = 3`（line 34）
   - `_deduplicate_past_cases()` 関数（lines 351–374）
   - `search()` 内の `items = _deduplicate_past_cases(items)`（line 123）
   - `search()` 内の `items = items[:top_k]`（line 124）
   - `search()` の `self._store.search(top_k=top_k * _DEDUP_FETCH_FACTOR, ...)` を `self._store.search(top_k=top_k, ...)` に戻す（line 108）
2. `test_rag_service.py` から以下のテスト関数を削除する
   - `test_deduplicate_past_cases_keeps_highest_score`（line 264）
   - `test_deduplicate_past_cases_keeps_different_titles`（line 277）
   - `test_deduplicate_past_cases_does_not_affect_faq`（line 287）
   - `test_deduplicate_past_cases_empty_list`（line 305）
   - `test_search_deduplicates_past_cases_via_service`（line 310）
   - `test_search_returns_top_k_after_dedup`（line 345）
   - `_make_past_case_item` / `_make_faq_item` ヘルパー（これらのテストだけで使われている場合）
3. `make test` / `make lint` / `make typecheck` ですべてグリーンを確認する

**Relevant Context**
- 変更対象ファイル: `backend/src/helpdesk/services/rag_service.py`（lines 34, 108, 123–124, 351–374）
- テストファイル: `backend/tests/unit/test_rag_service.py`（lines 264–399）
- Sub-Task 4 が完了していること（インポート段階での重複保証が前提）
