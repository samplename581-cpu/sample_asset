# Import Inquiry History Plan

## Overview

`assets/source/inquiry_history/` に追加された4ファイルの過去問い合わせ管理シート（Excel）を、
RAGの参照先である `data/seed/documents.json` へ取り込む。

既存の `import_business_tools.py` には影響を与えず、
新スクリプト `backend/scripts/import_inquiry_history.py` を新規作成する。

**対象ファイル:**
- `assets/source/inquiry_history/inquiry_history_2026_08.xlsx`
- `assets/source/inquiry_history/inquiry_history_2026_09.xlsx`
- `assets/source/inquiry_history/inquiry_history_2026_10.xlsx`
- `assets/source/inquiry_history/inquiry_history_2026_11.xlsx`

**出力先:** `data/seed/documents.json`（既存エントリに追記）

---

## Sub-Tasks

### Sub-Task 1: Excelの全列構造・データ確認

**Intent:** 4ファイルすべての列数・データの差異（月ごとに列が変わっていないか）を確認する。

**Expected Outcomes:**
- 4ファイルがすべて同じ列構成であることを確認する
- ヘッダー行が4行目にあることを確認する
- メールアドレス列（D列）が個人情報であることを明記する

**Todo List:**
- [ ] 09月・10月・11月のシートのヘッダー行を読み取り、08月と一致するか確認する
- [ ] 列構成の差異があれば記録する

**Relevant Context:**
- ヘッダー行: 4行目（A4=受付番号, B4=受付日時, ..., N4=備考）
- シート名: `問い合わせ一覧`
- 個人情報列（RAGに含めない）: D列（メールアドレス）、C列（お客様名）

**Status:** [ ] pending

---

### Sub-Task 2: import_inquiry_history.py の新規作成

**Intent:** inquiry_history/ フォルダ内の全Excelファイルを読み取り、
`document_type: "past_case"` のドキュメントとして変換するスクリプトを作成する。

**Expected Outcomes:**
- `uv run python backend/scripts/import_inquiry_history.py validate` でバリデーションのみ実行できる
- `uv run python backend/scripts/import_inquiry_history.py export` で documents.json へ追記できる
- 個人情報（メールアドレス・お客様名）はドキュメントのbodyに含めない
- 既存の documents.json（faq/classification_rule/priority_rule）のエントリは消さずに追記する

**Todo List:**
- [ ] `backend/scripts/import_inquiry_history.py` を新規作成する
- [ ] 既存スクリプトの `_Reader`・`normalize_text`・`normalize_datetime_jst` の実装パターンを参考にする
- [ ] 以下のマッピングでドキュメントを生成する:
  - `document_id`: `"past_case:{受付番号}"` (例: `"past_case:Q0801-01"`)
  - `title`: `"{商品名}: {問い合わせ内容（要約）}"` （商品名がない場合は要約のみ）
  - `body`: `"問い合わせ: {要約}\nカテゴリ: {カテゴリ}\n対応区分: {対応区分}\nFAQ番号: {FAQ番号}\n備考: {備考}"` （各値がNoneの場合は省略）
  - `document_type`: `"past_case"`
  - `source`: `"{ファイル名}#問い合わせ一覧!{行番号}"` (例: `"inquiry_history_2026_08.xlsx#問い合わせ一覧!5"`)
  - `category`: カテゴリ列の値
  - `updated_at`: 受付日時から日付部分（YYYY-MM-DD）
  - `access_scope`: `"default"`
  - `is_active`: `true`
- [ ] `validate` コマンドで読み取りとバリデーションのみ実行（ファイル変更なし）
- [ ] `export` コマンドで既存 documents.json に past_case エントリを追記して保存

**Relevant Context:**
- 既存スクリプト: `backend/scripts/import_business_tools.py`（パターン参考）
- 出力形式: `backend/scripts/import_business_tools.py` の `_document()` 関数を参照
- 受付日時（B列）はExcelシリアル値として格納されている（openpyxl が datetime に変換する）
- メールアドレス（D列）・お客様名（C列）は body に含めない
- FAQ番号がNullのレコードも valid（FAQで解決できなかったケース）

**Status:** [ ] pending

---

### Sub-Task 3: バリデーション実行・動作確認

**Intent:** 作成したスクリプトで実際のExcelファイルを読み取り、エラーなく変換できることを確認する。

**Expected Outcomes:**
- `validate` コマンドがエラーなく完了する
- `export` コマンド後、documents.json に past_case エントリが追記されている
- 既存の faq/classification_rule/priority_rule エントリが消えていない
- document_id の重複がない

**Todo List:**
- [ ] `uv run python backend/scripts/import_inquiry_history.py validate` を実行する
- [ ] エラーがあれば修正する
- [ ] `uv run python backend/scripts/import_inquiry_history.py export` を実行する
- [ ] `data/seed/documents.json` を確認し、past_case エントリが正しく追記されたことを確認する
- [ ] `uv run python backend/scripts/build_index.py` を実行してインデックスを再構築する

**Relevant Context:**
- 実行ディレクトリ: `c:\work\sample_asset`
- documents.json のエントリ数: 現在は faq×15 + classification_rule×5 + priority_rule×3 = 23件

**Status:** [ ] pending

---

### Sub-Task 4: コミット

**Intent:** 作成したスクリプトと更新された documents.json をコミットする。

**Expected Outcomes:**
- `import_inquiry_history.py` と `documents.json` がコミットされている

**Todo List:**
- [ ] `git add` で対象ファイルをステージする
- [ ] コミットメッセージを確認してコミットする

**Status:** [ ] pending
