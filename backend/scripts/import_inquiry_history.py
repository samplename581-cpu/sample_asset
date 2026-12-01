"""import_inquiry_history.py — 過去分の問い合わせ管理シートを documents.json へ取り込む。

Usage (from sample_asset/ directory):
    uv run python backend/scripts/import_inquiry_history.py validate
    uv run python backend/scripts/import_inquiry_history.py export

- validate: 読み取りとValidationのみ。出力ファイルを変更しない。
- export  : 既存の documents.json に past_case エントリを追記する。
            既存エントリ（faq / classification_rule / priority_rule）は保持する。

対象ファイル: assets/source/inquiry_history/*.xlsx
  シート名: 問い合わせ一覧
  ヘッダー行: 4行目
  列構成: A=受付番号, B=受付日時, C=お客様名(*), D=メールアドレス(*),
          E=注文番号, F=商品名, G=問い合わせ内容（要約）,
          H=カテゴリ, I=緊急度, J=対応区分, K=担当, L=ステータス,
          M=FAQ番号, N=備考
  (*) 個人情報のため body に含めない

エラーとLogには file / sheet / row / column / error_code だけを出力し、
セル本文・氏名・メール・注文番号は出力しない。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import openpyxl

_SCRIPT_DIR = Path(__file__).resolve().parent
_BASE_DIR = _SCRIPT_DIR.parent.parent  # sample_asset/

logger = logging.getLogger("import_inquiry_history")

JST = timezone(timedelta(hours=9))
SOURCE_DIR = _BASE_DIR / "assets" / "source" / "inquiry_history"
DOCUMENTS_PATH = _BASE_DIR / "data" / "seed" / "documents.json"
SHEET_NAME = "問い合わせ一覧"
HEADER_SEARCH_ROWS = 10
MAX_CELL_LENGTH = 4000

COLUMNS = (
    "受付番号",
    "受付日時",
    "商品名",
    "問い合わせ内容（要約）",
    "カテゴリ",
    "対応区分",
    "ステータス",
    "FAQ番号",
    "備考",
)


@dataclass(frozen=True)
class ImportIssue:
    file: str
    sheet: str | None
    row: int | None
    column: str | None
    error_code: str


class ImportValidationError(Exception):
    def __init__(self, issues: list[ImportIssue]) -> None:
        super().__init__(f"{len(issues)} validation issue(s)")
        self.issues = issues


# ---------------------------------------------------------------------------
# 正規化
# ---------------------------------------------------------------------------


def normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text or text == "—":
        return None
    return text


def normalize_date_from_datetime(value: Any) -> str | None:
    """openpyxl が返す datetime / float / str から YYYY-MM-DD を取得する。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    # Excelシリアル値（float）が文字列として来た場合
    if isinstance(value, (int, float)):
        # openpyxl は data_only=True で通常 datetime に変換済みだが念のため
        from openpyxl.utils.datetime import from_excel
        return from_excel(float(value)).date().isoformat()
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 読み取り
# ---------------------------------------------------------------------------


def _check_workbook_safety(path: Path, file: str, issues: list[ImportIssue]) -> bool:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except zipfile.BadZipFile:
        issues.append(ImportIssue(file, None, None, None, "INVALID_WORKBOOK"))
        return False
    unsafe = any(
        n.lower().endswith("vbaproject.bin")
        or n.startswith("xl/externalLinks/")
        or n.startswith("xl/embeddings/")
        for n in names
    )
    if unsafe:
        issues.append(ImportIssue(file, None, None, None, "UNSAFE_CONTENT"))
    return not unsafe


def read_sheet(
    path: Path, file: str, issues: list[ImportIssue]
) -> list[tuple[int, dict[str, Any]]]:
    """ヘッダー行を先頭10行から検出し、(行番号, {列名: 値}) のリストを返す。"""
    if not _check_workbook_safety(path, file, issues):
        return []

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if SHEET_NAME not in wb.sheetnames:
            issues.append(ImportIssue(file, SHEET_NAME, None, None, "SHEET_NOT_FOUND"))
            return []
        rows = list(wb[SHEET_NAME].iter_rows(values_only=True))
    finally:
        wb.close()

    # ヘッダー行を検出
    header_row: int | None = None
    index: dict[str, int] = {}
    for row_no, row in enumerate(rows[:HEADER_SEARCH_ROWS], start=1):
        labels = {
            normalize_text(cell): pos for pos, cell in enumerate(row) if normalize_text(cell)
        }
        if all(col in labels for col in COLUMNS):
            header_row = row_no
            index = {col: labels[col] for col in COLUMNS}
            break
    if header_row is None:
        issues.append(ImportIssue(file, SHEET_NAME, None, None, "HEADER_NOT_FOUND"))
        return []

    result: list[tuple[int, dict[str, Any]]] = []
    seen: set[str] = set()
    for row_no, row in enumerate(rows[header_row:], start=header_row + 1):
        record = {col: (row[pos] if pos < len(row) else None) for col, pos in index.items()}
        key = normalize_text(record["受付番号"])
        if key is None:
            continue
        if key in seen:
            issues.append(ImportIssue(file, SHEET_NAME, row_no, "受付番号", "DUPLICATE_ID"))
            continue
        seen.add(key)
        for col, val in record.items():
            if isinstance(val, str) and len(val) > MAX_CELL_LENGTH:
                issues.append(ImportIssue(file, SHEET_NAME, row_no, col, "VALUE_TOO_LONG"))
        result.append((row_no, record))
    return result


# ---------------------------------------------------------------------------
# 変換
# ---------------------------------------------------------------------------


def _build_body(rec: dict[str, Any]) -> str:
    summary = normalize_text(rec["問い合わせ内容（要約）"]) or ""
    lines = [f"問い合わせ: {summary}"]
    for col, label in (
        ("カテゴリ", "カテゴリ"),
        ("対応区分", "対応区分"),
        ("FAQ番号", "FAQ番号"),
        ("備考", "備考"),
    ):
        val = normalize_text(rec[col])
        if val:
            lines.append(f"{label}: {val}")
    return "\n".join(lines)


def build_documents(
    source_dir: Path, issues: list[ImportIssue]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """past_case ドキュメントを読み込み、(採択, 除外) のタプルを返す。

    同一タイトルが複数ある場合、updated_at が最も新しいものを採択する。
    updated_at が null のものは最古扱い（null 同士は document_id 辞書順で大きいほうを残す）。
    除外されたドキュメントは documents_excluded.json への保存用に返す。
    """
    xlsx_files = sorted(source_dir.glob("*.xlsx"))
    if not xlsx_files:
        logger.warning("No .xlsx files found in %s", source_dir)
        return [], []

    documents: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for xlsx_path in xlsx_files:
        file = xlsx_path.name
        rows = read_sheet(xlsx_path, file, issues)
        for row_no, rec in rows:
            ticket_id = normalize_text(rec["受付番号"]) or ""
            doc_id = f"past_case:{ticket_id}"

            if doc_id in seen_ids:
                issues.append(ImportIssue(file, SHEET_NAME, row_no, "受付番号", "DUPLICATE_ID"))
                continue
            seen_ids.add(doc_id)

            summary = normalize_text(rec["問い合わせ内容（要約）"]) or ""
            product = normalize_text(rec["商品名"])
            title = f"{product}: {summary}" if product else summary
            if not title:
                issues.append(
                    ImportIssue(file, SHEET_NAME, row_no, "問い合わせ内容（要約）", "MISSING_REQUIRED")
                )
                continue

            updated_at = normalize_date_from_datetime(rec["受付日時"])

            documents.append(
                {
                    "document_id": doc_id,
                    "title": title[:200],
                    "body": _build_body(rec),
                    "document_type": "past_case",
                    "source": f"{file}#問い合わせ一覧!{row_no}",
                    "category": normalize_text(rec["カテゴリ"]),
                    "updated_at": updated_at,
                    "access_scope": "default",
                    "is_active": True,
                }
            )

    # 同一タイトルの重複排除: updated_at 降順で最新1件を採択する
    # updated_at が null のものは最古扱い ("" < "YYYY-MM-DD" なので空文字でソートキーを統一)
    best: dict[str, dict[str, Any]] = {}
    for doc in documents:
        title = doc["title"]
        existing = best.get(title)
        if existing is None:
            best[title] = doc
            continue
        # 新しい updated_at を優先; 同値なら document_id が辞書順で大きいほうを優先
        new_key = (doc["updated_at"] or "", doc["document_id"])
        cur_key = (existing["updated_at"] or "", existing["document_id"])
        if new_key > cur_key:
            best[title] = doc

    adopted_ids = {doc["document_id"] for doc in best.values()}
    adopted = [doc for doc in documents if doc["document_id"] in adopted_ids]
    excluded = [doc for doc in documents if doc["document_id"] not in adopted_ids]

    if excluded:
        logger.info(
            "Excluded %d past_case document(s) with duplicate titles", len(excluded)
        )

    return adopted, excluded


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------


def _write_json_atomic(path: Path, data: object) -> None:
    """JSON を tmp 経由で原子的に書き出す。"""
    data_dir = path.parent
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mktemp(prefix=".import_tmp_", dir=data_dir, suffix=".json"))  # noqa: S306
    try:
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def export(
    documents: list[dict[str, Any]],
    excluded: list[dict[str, Any]],
    documents_path: Path = DOCUMENTS_PATH,
) -> None:
    """既存 documents.json の past_case エントリを新しいものに置き換えて保存する。

    除外されたドキュメントは documents_excluded.json に追記型で保存する。
    """
    existing: list[dict[str, Any]] = []
    if documents_path.exists():
        existing = json.loads(documents_path.read_bytes())

    # 既存の past_case エントリを除去して新規エントリを追加
    non_past_case = [d for d in existing if d.get("document_type") != "past_case"]
    merged = non_past_case + documents

    _write_json_atomic(documents_path, merged)
    logger.info("Wrote %d documents (%d past_case) to %s", len(merged), len(documents), documents_path)

    # 除外ドキュメントを蓄積保存する
    if excluded:
        excluded_path = documents_path.parent / "documents_excluded.json"
        existing_excluded: dict[str, dict[str, Any]] = {}
        if excluded_path.exists():
            for entry in json.loads(excluded_path.read_bytes()):
                existing_excluded[entry["document_id"]] = entry
        for doc in excluded:
            existing_excluded[doc["document_id"]] = doc
        sorted_excluded = sorted(existing_excluded.values(), key=lambda d: d["document_id"])
        _write_json_atomic(excluded_path, sorted_excluded)
        logger.info("Wrote %d excluded past_case document(s) to %s", len(existing_excluded), excluded_path)


def _log_issues(issues: list[ImportIssue]) -> None:
    for issue in issues:
        logger.error(json.dumps({"event": "import_failed", **asdict(issue)}, ensure_ascii=False))


def run(
    command: str,
    source_dir: Path = SOURCE_DIR,
    documents_path: Path = DOCUMENTS_PATH,
) -> int:
    issues: list[ImportIssue] = []
    adopted, excluded = build_documents(source_dir, issues)

    if issues:
        _log_issues(issues)
        return 1

    logger.info(
        "Validated %d past_case documents (%d excluded) from %s",
        len(adopted),
        len(excluded),
        source_dir,
    )

    if command == "export":
        export(adopted, excluded, documents_path)

    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    parser = argparse.ArgumentParser(
        description="過去分の問い合わせ管理シートを documents.json へ取り込む"
    )
    parser.add_argument("command", choices=["validate", "export"])
    args = parser.parse_args(argv)
    return run(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
