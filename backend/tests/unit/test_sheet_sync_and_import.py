from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import openpyxl
import pytest
from helpdesk.adapters.sheet_excel import DUE_HEADER, FIRST_RESPONSE_HEADER, ExcelSheetExporter
from helpdesk.domain.models import Ticket

_PROJECT = Path(__file__).resolve().parents[3]
_TEMPLATE = _PROJECT / "assets" / "source" / "business_tools" / "inquiry_management.xlsx"
sys.path.insert(0, str(_PROJECT / "backend" / "scripts"))

from import_case_history import build_case_history, parse_orders_html  # noqa: E402


def _ticket(i: int, **kw: object) -> Ticket:
    base: dict[str, object] = {
        "ticket_id": f"Q1201-{i:02d}" if i < 100 else f"Q1201-{i}",
        "title": "t",
        "description": f"問い合わせ{i}",
        "created_at": datetime(2026, 12, 1, 0, 0, tzinfo=UTC) + timedelta(minutes=i),
        "customer_name": "テスト 太郎",
        "status": "未対応",
    }
    base.update(kw)
    return Ticket.model_validate(base)


def _exporter(tmp_path: Path) -> ExcelSheetExporter:
    return ExcelSheetExporter(
        str(_TEMPLATE),
        str(tmp_path / "out.xlsx"),
        due_at_fn=lambda t: t.created_at + timedelta(hours=9),
    )


def test_upsert_overwrites_same_row(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    assert ex.upsert_ticket(_ticket(1))
    assert ex.upsert_ticket(_ticket(1, category="配送関連", priority="高", status="対応中"))
    ws = openpyxl.load_workbook(tmp_path / "out.xlsx").worksheets[0]
    header = {c.value: c.column for c in ws[4] if c.value}
    assert ws.cell(5, header["受付番号"]).value == "Q1201-01"
    assert ws.cell(5, header["カテゴリ"]).value == "配送関連"
    assert ws.cell(5, header["緊急度"]).value == "高"
    assert ws.cell(6, header["受付番号"]).value is None


def test_extra_columns_are_added_with_deadline(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    responded = _ticket(1, first_response_at=datetime(2026, 12, 1, 1, 0, tzinfo=UTC), first_response_type="回答")
    ex.upsert_ticket(responded)
    ws = openpyxl.load_workbook(tmp_path / "out.xlsx").worksheets[0]
    header = {c.value: c.column for c in ws[4] if c.value}
    assert DUE_HEADER in header and FIRST_RESPONSE_HEADER in header
    assert ws.cell(5, header[DUE_HEADER]).value == "2026/12/01 18:01"
    assert ws.cell(5, header[FIRST_RESPONSE_HEADER]).value == "2026/12/01 10:00（回答）"


def test_rebuild_widens_dropdowns_and_formulas(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    assert ex.rebuild([_ticket(i) for i in range(1, 251)])
    wb = openpyxl.load_workbook(tmp_path / "out.xlsx")
    ws = wb.worksheets[0]
    ends = {int(str(dv.sqref).split(":")[-1].lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")) for dv in ws.data_validations.dataValidation}
    assert min(ends) >= 254
    formulas = [c.value for row in wb.worksheets[1].iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert formulas and not any("$204" in f for f in formulas)


def test_to_bytes_does_not_touch_output(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    data = ex.to_bytes([_ticket(1)])
    assert data[:2] == b"PK"
    assert not (tmp_path / "out.xlsx").exists()


def test_build_case_history_drops_personal_columns() -> None:
    rows = [
        {"受付番号": "Q0801-01", "お客様名": "山田 花子", "メールアドレス": "h@example.com", "注文番号": "MK-1",
         "商品名": "ソファ", "問い合わせ内容（要約）": "返品したい", "カテゴリ": "注文変更・キャンセル",
         "緊急度": "中", "対応区分": "FAQで回答", "担当": "窓口担当", "FAQ番号": "FAQ-12", "備考": None,
         "受付日時": datetime(2026, 8, 1, 9, 0)},
        {"受付番号": "Q0801-02", "お客様名": "佐藤 一郎", "メールアドレス": "s@example.com", "注文番号": "—",
         "商品名": "棚", "問い合わせ内容（要約）": "返品したい", "カテゴリ": "注文変更・キャンセル",
         "緊急度": "低", "対応区分": "FAQで回答", "担当": "窓口担当", "FAQ番号": "FAQ-12", "備考": "写真あり",
         "受付日時": datetime(2026, 9, 1, 9, 0)},
    ]  # fmt: skip
    cases = build_case_history(rows)
    assert len(cases) == 1
    c = cases[0]
    assert c["count"] == 2
    assert c["labels"]["priority"] == {"中": 1, "低": 1}
    assert c["months"] == {"2026-08": 1, "2026-09": 1}
    text = str(cases)
    for pii in ("山田", "h@example.com", "MK-1", "Q0801"):
        assert pii not in text


def test_parse_orders_html() -> None:
    html = """<script>
    const ORDERS = [
      { no:'MK-1', date:'11/02', name:'加藤 誠', kana:'カトウ', tel:'090-****-1', area:'x', item:'ソファ「モリ」',
        code:'SF-1', color:'グレー', qty:1, price:1, channel:'オンライン', ship:'出荷前', plan:'11/24', setup:'あり',
        hist:['11/02 注文受付','11/04 出荷'] },
    ];
    </script>"""
    orders = parse_orders_html(html)
    assert orders[0]["order_number"] == "MK-1"
    assert orders[0]["delivery_date"] == "2026-11-24"
    assert orders[0]["history"] == ["11/02 注文受付", "11/04 出荷"]
    assert "tel" not in orders[0] and "price" not in orders[0]


def _row(path: Path, ticket_id: str) -> dict[str, object]:
    ws = openpyxl.load_workbook(path).worksheets[0]
    header = {c.value: c.column for c in ws[4] if c.value}
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, header["受付番号"]).value == ticket_id:
            return {h: ws.cell(r, col).value for h, col in header.items()} | {"_row": r}
    raise AssertionError(ticket_id)


def test_human_edits_in_excel_are_kept(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    t1 = _ticket(1)
    ex.upsert_ticket(t1)
    wb = openpyxl.load_workbook(tmp_path / "out.xlsx")
    ws = wb.worksheets[0]
    header = {c.value: c.column for c in ws[4] if c.value}
    ws.cell(5, header["ステータス"]).value = "完了"
    ws.cell(5, header["備考"]).value = "配送センターで対応済み"
    wb.save(tmp_path / "out.xlsx")

    t2 = t1.model_copy(update={"status": "対応中", "category": "配送関連", "priority": "高", "version": 2})
    ex.upsert_ticket(t2, previous=t1)
    row = _row(tmp_path / "out.xlsx", "Q1201-01")
    assert row["ステータス"] == "完了"
    assert row["備考"] == "配送センターで対応済み"
    assert row["カテゴリ"] == "配送関連"
    assert row["緊急度"] == "高"


def test_app_updates_cells_nobody_touched(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    t1 = _ticket(1)
    ex.upsert_ticket(t1)
    t2 = t1.model_copy(update={"status": "対応中", "version": 2})
    ex.upsert_ticket(t2, previous=t1)
    assert _row(tmp_path / "out.xlsx", "Q1201-01")["ステータス"] == "対応中"


def test_new_rows_are_appended_after_last_row(tmp_path: Path) -> None:
    ex = _exporter(tmp_path)
    ex.upsert_ticket(_ticket(1))
    ex.upsert_ticket(_ticket(2))
    wb = openpyxl.load_workbook(tmp_path / "out.xlsx")
    ws = wb.worksheets[0]
    header = {c.value: c.column for c in ws[4] if c.value}
    ws.cell(5, header["受付番号"]).value = None
    wb.save(tmp_path / "out.xlsx")
    ex.upsert_ticket(_ticket(3))
    assert _row(tmp_path / "out.xlsx", "Q1201-03")["_row"] == 7


def test_locked_file_is_queued_and_flushed_later(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ex = _exporter(tmp_path)
    ex.upsert_ticket(_ticket(1))
    real_save = ex._save_atomic

    def locked(wb: object) -> None:
        raise PermissionError

    monkeypatch.setattr(ex, "_save_atomic", locked)
    assert ex.upsert_ticket(_ticket(2)) is False
    assert ex.pending_count == 1
    assert (tmp_path / "out.xlsx.pending.json").exists()

    reloaded = _exporter(tmp_path)
    assert reloaded.pending_count == 1

    monkeypatch.setattr(ex, "_save_atomic", real_save)
    tickets = {"Q1201-02": _ticket(2)}
    assert ex.flush_pending(tickets.get) == 1
    assert ex.pending_count == 0
    assert not (tmp_path / "out.xlsx.pending.json").exists()
    assert _row(tmp_path / "out.xlsx", "Q1201-02")["受付番号"] == "Q1201-02"
