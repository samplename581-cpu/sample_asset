"""Unit tests for backend/scripts/import_inquiry_history.py."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import openpyxl

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "import_inquiry_history.py"

_spec = importlib.util.spec_from_file_location("import_inquiry_history", _SCRIPT)
assert _spec is not None and _spec.loader is not None
iih = importlib.util.module_from_spec(_spec)
sys.modules["import_inquiry_history"] = iih
_spec.loader.exec_module(iih)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

_HEADER = (
    "受付番号",
    "受付日時",
    "お客様名",
    "メールアドレス",
    "注文番号",
    "商品名",
    "問い合わせ内容（要約）",
    "カテゴリ",
    "緊急度",
    "対応区分",
    "担当",
    "ステータス",
    "FAQ番号",
    "備考",
)


def _make_xlsx(tmp_path: Path, rows: list[tuple[Any, ...]]) -> Path:
    """ヘッダー + データ行の最小限 xlsx を生成して返す。"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "test_history.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = iih.SHEET_NAME
    ws.append(_HEADER)
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path.parent  # source_dir として渡す


def _doc(
    ticket_id: str,
    summary: str,
    product: str | None = None,
    updated_at: str | None = "2026-10-01",
) -> tuple[Any, ...]:
    """テスト用の行データを作る。"""
    return (
        ticket_id,       # 受付番号
        updated_at,      # 受付日時
        "テスト客",       # お客様名 (個人情報、bodyに含まれない)
        "test@example.com",  # メールアドレス
        None,            # 注文番号
        product,         # 商品名
        summary,         # 問い合わせ内容（要約）
        None,            # カテゴリ
        None,            # 緊急度
        None,            # 対応区分
        None,            # 担当
        None,            # ステータス
        None,            # FAQ番号
        None,            # 備考
    )


# ---------------------------------------------------------------------------
# build_documents — タイトル重複排除
# ---------------------------------------------------------------------------


def test_dedup_title_keeps_newest(tmp_path: Path) -> None:
    """同一タイトルが2件ある場合、updated_at が新しいほうが採択される。"""
    source_dir = _make_xlsx(
        tmp_path,
        [
            _doc("Q-001", "引き出しが閉まらない", product="チェスト", updated_at="2026-09-01"),
            _doc("Q-002", "引き出しが閉まらない", product="チェスト", updated_at="2026-10-15"),
        ],
    )
    issues: list[object] = []
    adopted, excluded = iih.build_documents(source_dir, issues)

    assert len(adopted) == 1
    assert adopted[0]["document_id"] == "past_case:Q-002"
    assert len(excluded) == 1
    assert excluded[0]["document_id"] == "past_case:Q-001"
    assert issues == []


def test_dedup_title_older_excluded(tmp_path: Path) -> None:
    """除外されたドキュメントは excluded リストに含まれること。"""
    source_dir = _make_xlsx(
        tmp_path,
        [
            _doc("Q-001", "脚がガタつく", product="テーブル", updated_at="2026-08-01"),
            _doc("Q-002", "脚がガタつく", product="テーブル", updated_at="2026-11-01"),
            _doc("Q-003", "脚がガタつく", product="テーブル", updated_at="2026-09-01"),
        ],
    )
    issues: list[object] = []
    adopted, excluded = iih.build_documents(source_dir, issues)

    assert len(adopted) == 1
    assert adopted[0]["document_id"] == "past_case:Q-002"
    assert len(excluded) == 2
    excluded_ids = {d["document_id"] for d in excluded}
    assert excluded_ids == {"past_case:Q-001", "past_case:Q-003"}


def test_dedup_title_null_updated_at_treated_as_oldest(tmp_path: Path) -> None:
    """updated_at が null のものは最古扱い。日付ありが優先される。"""
    source_dir = _make_xlsx(
        tmp_path,
        [
            _doc("Q-001", "色が違う", product="ソファ", updated_at=None),
            _doc("Q-002", "色が違う", product="ソファ", updated_at="2026-10-01"),
        ],
    )
    issues: list[object] = []
    adopted, excluded = iih.build_documents(source_dir, issues)

    assert len(adopted) == 1
    assert adopted[0]["document_id"] == "past_case:Q-002"
    assert excluded[0]["document_id"] == "past_case:Q-001"


def test_dedup_title_both_null_keeps_larger_document_id(tmp_path: Path) -> None:
    """updated_at が両方 null の場合、document_id 辞書順で大きいほうが残る。"""
    source_dir = _make_xlsx(
        tmp_path,
        [
            _doc("Q-001", "傷がある", product="ベッド", updated_at=None),
            _doc("Q-002", "傷がある", product="ベッド", updated_at=None),
        ],
    )
    issues: list[object] = []
    adopted, excluded = iih.build_documents(source_dir, issues)

    assert len(adopted) == 1
    assert adopted[0]["document_id"] == "past_case:Q-002"
    assert excluded[0]["document_id"] == "past_case:Q-001"


def test_dedup_title_different_titles_both_kept(tmp_path: Path) -> None:
    """タイトルが異なる場合は両方採択される。"""
    source_dir = _make_xlsx(
        tmp_path,
        [
            _doc("Q-001", "引き出しが閉まらない", product="チェスト"),
            _doc("Q-002", "扉がガタつく", product="チェスト"),
        ],
    )
    issues: list[object] = []
    adopted, excluded = iih.build_documents(source_dir, issues)

    assert len(adopted) == 2
    assert excluded == []


def test_dedup_title_no_duplicates_returns_empty_excluded(tmp_path: Path) -> None:
    """重複タイトルがない場合、excluded は空リスト。"""
    source_dir = _make_xlsx(
        tmp_path,
        [
            _doc("Q-001", "問い合わせA"),
            _doc("Q-002", "問い合わせB"),
        ],
    )
    issues: list[object] = []
    adopted, excluded = iih.build_documents(source_dir, issues)

    assert len(adopted) == 2
    assert excluded == []


# ---------------------------------------------------------------------------
# export — documents_excluded.json への蓄積保存
# ---------------------------------------------------------------------------


def _make_doc(document_id: str, title: str, updated_at: str | None = "2026-10-01") -> dict[str, Any]:
    return {
        "document_id": document_id,
        "title": title,
        "body": f"問い合わせ: {title}",
        "document_type": "past_case",
        "source": "test.xlsx#問い合わせ一覧!2",
        "category": None,
        "updated_at": updated_at,
        "access_scope": "default",
        "is_active": True,
    }


def test_export_writes_excluded_file(tmp_path: Path) -> None:
    """export 後に documents_excluded.json が生成されること。"""
    docs_path = tmp_path / "seed" / "documents.json"
    adopted = [_make_doc("past_case:Q-002", "タイトルA")]
    excluded = [_make_doc("past_case:Q-001", "タイトルA", updated_at="2026-09-01")]

    iih.export(adopted, excluded, documents_path=docs_path)

    excluded_path = tmp_path / "seed" / "documents_excluded.json"
    assert excluded_path.exists()
    data = json.loads(excluded_path.read_text(encoding="utf-8"))
    assert len(data) == 1
    assert data[0]["document_id"] == "past_case:Q-001"


def test_export_excluded_accumulates_across_runs(tmp_path: Path) -> None:
    """2回目の export で既存エントリが保持され、同 document_id は上書きされること。"""
    docs_path = tmp_path / "seed" / "documents.json"

    # 1回目: Q-001 を除外
    iih.export(
        [_make_doc("past_case:Q-002", "タイトルA")],
        [_make_doc("past_case:Q-001", "タイトルA", updated_at="2026-09-01")],
        documents_path=docs_path,
    )

    # 2回目: Q-003 を除外、Q-001 は updated_at を変えて再度除外（上書き確認）
    updated_q001 = _make_doc("past_case:Q-001", "タイトルA", updated_at="2026-08-01")
    iih.export(
        [_make_doc("past_case:Q-002", "タイトルA")],
        [_make_doc("past_case:Q-003", "タイトルB", updated_at="2026-09-01"), updated_q001],
        documents_path=docs_path,
    )

    excluded_path = tmp_path / "seed" / "documents_excluded.json"
    data = json.loads(excluded_path.read_text(encoding="utf-8"))
    by_id = {d["document_id"]: d for d in data}

    assert set(by_id.keys()) == {"past_case:Q-001", "past_case:Q-003"}
    assert by_id["past_case:Q-001"]["updated_at"] == "2026-08-01"  # 上書きされた


def test_export_no_excluded_does_not_write_excluded_file(tmp_path: Path) -> None:
    """除外なしの場合、documents_excluded.json は生成されない。"""
    docs_path = tmp_path / "seed" / "documents.json"
    iih.export([_make_doc("past_case:Q-001", "タイトルA")], [], documents_path=docs_path)

    excluded_path = tmp_path / "seed" / "documents_excluded.json"
    assert not excluded_path.exists()


# ---------------------------------------------------------------------------
# run — validate は excluded ファイルを書かない
# ---------------------------------------------------------------------------


def test_run_validate_does_not_write_excluded(tmp_path: Path) -> None:
    """validate コマンドは documents_excluded.json を生成しない。"""
    source_dir = _make_xlsx(
        tmp_path / "src",
        [
            _doc("Q-001", "引き出しが閉まらない", product="チェスト", updated_at="2026-09-01"),
            _doc("Q-002", "引き出しが閉まらない", product="チェスト", updated_at="2026-10-01"),
        ],
    )
    docs_path = tmp_path / "out" / "documents.json"
    ret = iih.run("validate", source_dir=source_dir, documents_path=docs_path)

    assert ret == 0
    assert not docs_path.exists()
    assert not (tmp_path / "out" / "documents_excluded.json").exists()


def test_run_export_writes_excluded(tmp_path: Path) -> None:
    """export コマンドは重複タイトルがある場合に documents_excluded.json を生成する。"""
    source_dir = _make_xlsx(
        tmp_path / "src",
        [
            _doc("Q-001", "引き出しが閉まらない", product="チェスト", updated_at="2026-09-01"),
            _doc("Q-002", "引き出しが閉まらない", product="チェスト", updated_at="2026-10-01"),
            _doc("Q-003", "扉がガタつく", product="チェスト", updated_at="2026-10-01"),
        ],
    )
    docs_path = tmp_path / "out" / "documents.json"
    ret = iih.run("export", source_dir=source_dir, documents_path=docs_path)

    assert ret == 0
    adopted_data = json.loads(docs_path.read_text(encoding="utf-8"))
    past_cases = [d for d in adopted_data if d.get("document_type") == "past_case"]
    assert len(past_cases) == 2  # Q-002 と Q-003

    excluded_path = tmp_path / "out" / "documents_excluded.json"
    assert excluded_path.exists()
    exc_data = json.loads(excluded_path.read_text(encoding="utf-8"))
    assert len(exc_data) == 1
    assert exc_data[0]["document_id"] == "past_case:Q-001"
