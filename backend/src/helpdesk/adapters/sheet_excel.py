from __future__ import annotations

import io
import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable
from copy import copy
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.utils import get_column_letter

from helpdesk.domain.models import Ticket

logger = logging.getLogger(__name__)

_JST = ZoneInfo("Asia/Tokyo")

DUE_HEADER = "初回返信期限"
FIRST_RESPONSE_HEADER = "初回返信日時"
INTERNAL_HEADER = "専門部署へ連絡"
EXTRA_HEADERS = (DUE_HEADER, FIRST_RESPONSE_HEADER, INTERNAL_HEADER)

_HEADER_TO_FIELD: dict[str, str] = {
    "受付番号": "ticket_id",
    "受付日時": "_received_at",
    "お客様名": "customer_name",
    "メールアドレス": "customer_email",  # 見出しがある場合のみ
    "注文番号": "_order_number",  # None → "—"
    "商品名": "_product_name",  # None → "—"
    "問い合わせ内容（要約）": "description",
    "カテゴリ": "category",
    "緊急度": "priority",
    "対応区分": "handling_type",
    "担当": "assigned_team",
    "ステータス": "status",
    "FAQ番号": "faq_id",
    "備考": "_notes",  # has_attachment 考慮
    DUE_HEADER: "_due_at",
    FIRST_RESPONSE_HEADER: "_first_response_at",
    INTERNAL_HEADER: "_internal",
}

_APP_OWNED = {"_due_at", "_first_response_at", "_internal"}

_RANGE_END = re.compile(r"(\$?[A-Z]{1,3}\$?)(\d+)(?=[,\s)\"]|$)")
_CAPACITY_MARGIN = 200


def _fmt_jst(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(_JST).strftime("%Y/%m/%d %H:%M")


DueAtFn = Callable[[Ticket], datetime]


def _norm(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _same(a: Any, b: Any) -> bool:
    return _norm(a) == _norm(b)


class ExcelSheetExporter:
    def __init__(
        self, template_path: str, output_path: str, due_at_fn: DueAtFn | None = None
    ) -> None:
        self._template_path = Path(template_path)
        self._output_path = Path(output_path)
        self._due_at_fn = due_at_fn
        self._lock = threading.Lock()
        self._pending_path = self._output_path.with_name(self._output_path.name + ".pending.json")
        self._pending: dict[str, dict[str, Any] | None] = self._load_pending()

    @property
    def output_path(self) -> Path:
        return self._output_path

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def pending_ids(self) -> list[str]:
        return list(self._pending)

    def read_rows(self) -> tuple[list[str], list[list[str]]]:
        if not self._output_path.exists():
            return [], []
        data = self._output_path.read_bytes()
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            header_row: int | None = None
            headers: list[str] = []
            rows: list[list[str]] = []
            for idx, values in enumerate(ws.iter_rows(values_only=True), start=1):
                if header_row is None:
                    if idx > 30:
                        break
                    if "受付番号" in values:
                        header_row = idx
                        last = max(i for i, v in enumerate(values) if v is not None)
                        headers = [_norm(v) for v in values[: last + 1]]
                    continue
                cells = [_norm(v) for v in values[: len(headers)]]
                cells += [""] * (len(headers) - len(cells))
                if cells[headers.index("受付番号")]:
                    rows.append(cells)
            return headers, rows
        finally:
            wb.close()

    def append_ticket(self, ticket: Ticket) -> None:
        self.upsert_ticket(ticket)

    def upsert_ticket(self, ticket: Ticket, previous: Ticket | None = None) -> bool:
        with self._lock:
            if ticket.ticket_id not in self._pending:
                self._pending[ticket.ticket_id] = previous.model_dump(mode="json") if previous else None
            ok = self._write_batch({ticket.ticket_id: ticket})
            return ok

    def flush_pending(self, load: Callable[[str], Ticket | None]) -> int:
        with self._lock:
            if not self._pending:
                return 0
            tickets = {tid: t for tid in list(self._pending) if (t := load(tid)) is not None}
            for tid in list(self._pending):
                if tid not in tickets:
                    self._pending.pop(tid, None)
            if tickets and self._write_batch(tickets):
                return len(tickets)
            self._save_pending()
            return 0

    def _write_batch(self, extra: dict[str, Ticket]) -> bool:
        try:
            self._ensure_output_exists()
            wb = openpyxl.load_workbook(self._output_path)
            ws = wb.worksheets[0]
            header_row, col_map = self._detect_header(ws)
            if header_row is None or "受付番号" not in col_map:
                logger.warning("sheet_exporter: 見出し行が見つかりません。")
                return False
            col_map = self._ensure_extra_headers(ws, header_row, col_map)
            id_col = col_map["受付番号"]
            last_row = header_row
            for tid, ticket in extra.items():
                prev_raw = self._pending.get(tid)
                previous = Ticket.model_validate(prev_raw) if prev_raw else None
                row_num = self._find_row(ws, header_row, id_col, tid)
                if row_num is None:
                    row_num = self._find_append_row(ws, header_row, id_col)
                    self._write_row(ws, row_num, col_map, ticket)
                else:
                    self._merge_row(ws, row_num, col_map, ticket, previous)
                last_row = max(last_row, row_num)
            self._ensure_capacity(wb, ws, last_row)
            self._save_atomic(wb)
            for tid in extra:
                self._pending.pop(tid, None)
            self._save_pending()
            return True
        except PermissionError:
            logger.warning(
                "sheet_exporter: ファイルが開かれているため反映待ちにしました。pending=%d",
                len(self._pending),
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("sheet_exporter: 書き込みエラー (%s)。pending=%d", type(exc).__name__, len(self._pending))
        self._save_pending()
        return False

    def _load_pending(self) -> dict[str, dict[str, Any] | None]:
        try:
            data = json.loads(self._pending_path.read_text(encoding="utf-8"))
            return dict(data) if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}

    def _save_pending(self) -> None:
        try:
            if self._pending:
                self._pending_path.parent.mkdir(parents=True, exist_ok=True)
                self._pending_path.write_text(json.dumps(self._pending, ensure_ascii=False), encoding="utf-8")
            elif self._pending_path.exists():
                self._pending_path.unlink()
        except OSError:
            logger.error("sheet_exporter: 反映待ちの保存に失敗しました。")

    def rebuild(self, tickets: list[Ticket]) -> bool:
        """テンプレートから出力ファイルを作り直し、全チケットを古い順に書き込む。"""
        with self._lock:
            try:
                wb = self._build_workbook(tickets)
                if wb is None:
                    return False
                self._save_atomic(wb)
                self._pending.clear()
                self._save_pending()
                return True
            except PermissionError:
                logger.error("sheet_exporter: rebuild: ファイルが開かれていて保存できません。")
            except Exception as exc:  # noqa: BLE001
                logger.error("sheet_exporter: rebuild エラー (%s)。", type(exc).__name__)
            return False

    def to_bytes(self, tickets: list[Ticket]) -> bytes:
        wb = self._build_workbook(tickets)
        if wb is None:
            raise ValueError("テンプレートに見出し行がありません")
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_workbook(self, tickets: list[Ticket]) -> Any | None:
        wb = openpyxl.load_workbook(self._template_path)
        ws = wb.worksheets[0]
        header_row, col_map = self._detect_header(ws)
        if header_row is None or "受付番号" not in col_map:
            logger.warning("sheet_exporter: 見出し行が見つかりません。")
            return None
        self._clear_data_rows(ws, header_row)
        col_map = self._ensure_extra_headers(ws, header_row, col_map)
        row_num = header_row
        for ticket in sorted(tickets, key=lambda t: (t.created_at, t.ticket_id)):
            row_num += 1
            self._write_row(ws, row_num, col_map, ticket)
        self._ensure_capacity(wb, ws, row_num)
        return wb

    def _cell_value(self, ticket: Ticket, key: str) -> Any:
        if key == "_received_at":
            return _fmt_jst(ticket.created_at)
        if key == "_order_number":
            return ticket.order_number if ticket.order_number is not None else "—"
        if key == "_product_name":
            return ticket.product_name if ticket.product_name is not None else "—"
        if key == "_notes":
            if ticket.notes is not None:
                return ticket.notes
            return "写真あり" if ticket.has_attachment else None
        if key == "_due_at":
            if self._due_at_fn is None:
                return None
            return _fmt_jst(self._due_at_fn(ticket))
        if key == "_first_response_at":
            if ticket.first_response_at is None:
                return None
            label = f"（{ticket.first_response_type}）" if ticket.first_response_type else ""
            return f"{_fmt_jst(ticket.first_response_at)}{label}"
        if key == "_internal":
            if not ticket.internal_messages:
                return None
            last = ticket.internal_messages[-1]
            return f"{_fmt_jst(last.sent_at)}（{last.to_team}）"
        return getattr(ticket, key, None)

    def _ensure_output_exists(self) -> None:
        """出力ファイルがなければテンプレートをコピーして初期化する。"""
        if self._output_path.exists():
            return
        wb = openpyxl.load_workbook(self._template_path)
        ws = wb.worksheets[0]
        header_row, col_map = self._detect_header(ws)
        if header_row is not None:
            self._clear_data_rows(ws, header_row)
            self._ensure_extra_headers(ws, header_row, col_map)
        self._save_atomic(wb)

    @staticmethod
    def _clear_data_rows(ws: Any, header_row: int) -> None:
        for row in ws.iter_rows(min_row=header_row + 1):
            for cell in row:
                cell.value = None

    @staticmethod
    def _detect_header(ws: Any) -> tuple[int | None, dict[str, int]]:
        """見出し行の行番号と「見出し名 → 列番号（1始まり）」の対応表を返す。"""
        for row in ws.iter_rows(max_row=30):
            for cell in row:
                if cell.value == "受付番号":
                    header_row_num = int(cell.row)
                    col_map: dict[str, int] = {}
                    for c in ws[header_row_num]:
                        if c.value is not None:
                            col_map[str(c.value)] = int(c.column)
                    return header_row_num, col_map
        return None, {}

    @staticmethod
    def _ensure_extra_headers(ws: Any, header_row: int, col_map: dict[str, int]) -> dict[str, int]:
        col_map = dict(col_map)
        last_col = max(col_map.values())
        for header in EXTRA_HEADERS:
            if header in col_map:
                continue
            last_col += 1
            src = ws.cell(row=header_row, column=last_col - 1)
            dst = ws.cell(row=header_row, column=last_col)
            dst.value = header
            if src.has_style:
                dst.font = copy(src.font)
                dst.fill = copy(src.fill)
                dst.border = copy(src.border)
                dst.alignment = copy(src.alignment)
            ws.column_dimensions[get_column_letter(last_col)].width = 20
            col_map[header] = last_col
        return col_map

    @staticmethod
    def _find_row(ws: Any, header_row: int, id_col: int, ticket_id: str) -> int | None:
        for row in ws.iter_rows(min_row=header_row + 1, min_col=id_col, max_col=id_col):
            if row[0].value == ticket_id:
                return int(row[0].row)
        return None

    @staticmethod
    def _find_append_row(ws: Any, header_row: int, id_col: int) -> int:
        last = header_row
        for row in ws.iter_rows(min_row=header_row + 1, min_col=id_col, max_col=id_col):
            cell = row[0]
            if cell.value is not None and str(cell.value).strip() != "":
                last = int(cell.row)
        return last + 1

    def _merge_row(
        self, ws: Any, row_num: int, col_map: dict[str, int], ticket: Ticket, previous: Ticket | None
    ) -> None:
        for header_name, key in _HEADER_TO_FIELD.items():
            col = col_map.get(header_name)
            if col is None:
                continue
            cell = ws.cell(row=row_num, column=col)
            new = self._cell_value(ticket, key)
            current = cell.value
            if key in _APP_OWNED or current is None or str(current).strip() == "":
                cell.value = new
            elif previous is not None and _same(current, self._cell_value(previous, key)):
                cell.value = new

    def _write_row(self, ws: Any, row_num: int, col_map: dict[str, int], ticket: Ticket) -> None:
        for header_name, key in _HEADER_TO_FIELD.items():
            col = col_map.get(header_name)
            if col is None:
                continue
            ws.cell(row=row_num, column=col).value = self._cell_value(ticket, key)

    @staticmethod
    def _ensure_capacity(wb: Any, ws: Any, last_row: int) -> None:
        current_end = 0
        for dv in ws.data_validations.dataValidation:
            for rng in str(dv.sqref).split():
                m = re.search(r"(\d+)$", rng)
                if m:
                    current_end = max(current_end, int(m.group(1)))
        if current_end == 0 or last_row <= current_end:
            return
        new_end = last_row + _CAPACITY_MARGIN

        def widen(text: str) -> str:
            return _RANGE_END.sub(
                lambda m: f"{m.group(1)}{new_end}" if int(m.group(2)) == current_end else m.group(0),
                text,
            )

        for dv in ws.data_validations.dataValidation:
            dv.sqref = openpyxl.worksheet.cell_range.MultiCellRange(widen(str(dv.sqref)))
        for other in wb.worksheets[1:]:
            for row in other.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.value = widen(cell.value)

    def _save_atomic(self, wb: Any) -> None:
        """一時ファイルに保存してからアトミックに置き換える。"""
        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            suffix=".xlsx", dir=self._output_path.parent, delete=False
        ) as tf:
            temp_name = tf.name
        try:
            wb.save(temp_name)
            os.replace(temp_name, self._output_path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
