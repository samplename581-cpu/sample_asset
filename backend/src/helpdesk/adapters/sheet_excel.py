"""ExcelSheetExporter — openpyxl を使った「問い合わせ管理シート」の書き出しアダプター。

お客様 FB（12/1）「Excel をメインで見る」「他の部署は Excel で連携する」を受けて、
アプリで変えた判定・ステータス・初回返信も Excel に反映する（アプリが正、Excel は写し）。

書き込みルール:
- 見出し行は「受付番号」というセル値を持つ行として検出し、列は見出し名で特定する
  （メールアドレス列のある 14 列版・ない 13 列版の両方に対応）
- 受付番号が同じ行があれば上書き、なければ最初の空き行に追記する（行の挿入はしない）
- 見出しの右端に「初回返信期限」「初回返信日時」列を足す（お客様のシートにない情報のため）
- 行数がテンプレートの入力規則・集計式の範囲を超えたら、範囲を広げる
- 出力ファイルがない場合はテンプレートをコピーして初期化（テンプレート自体は変更しない）
- 一時ファイル経由の保存（アトミック）＋スレッドロック
- ログには ticket_id とエラー種別のみ（個人情報は出さない）
"""

from __future__ import annotations

import io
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
EXTRA_HEADERS = (DUE_HEADER, FIRST_RESPONSE_HEADER)

# 見出し名 → Ticket 属性 or 特殊処理キー
_HEADER_TO_FIELD: dict[str, str] = {
    "受付番号": "ticket_id",
    "受付日時": "_received_at",  # 日本時間に変換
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
}

# テンプレートの入力規則・集計式が参照する最終行（例: $H$5:$H$204 の 204）
_RANGE_END = re.compile(r"(\$?[A-Z]{1,3}\$?)(\d+)(?=[,\s)\"]|$)")
_CAPACITY_MARGIN = 200


def _fmt_jst(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(_JST).strftime("%Y/%m/%d %H:%M")


DueAtFn = Callable[[Ticket], datetime]


class ExcelSheetExporter:
    """Excel シートへの追記・更新・再構築を担うアダプター。"""

    def __init__(
        self, template_path: str, output_path: str, due_at_fn: DueAtFn | None = None
    ) -> None:
        self._template_path = Path(template_path)
        self._output_path = Path(output_path)
        self._due_at_fn = due_at_fn
        self._lock = threading.Lock()

    @property
    def output_path(self) -> Path:
        return self._output_path

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def append_ticket(self, ticket: Ticket) -> None:
        """新しい問い合わせを書き出す（同じ受付番号があれば上書き = 冪等）。"""
        self.upsert_ticket(ticket)

    def upsert_ticket(self, ticket: Ticket) -> bool:
        """チケット1件を出力ファイルに反映する。失敗しても例外は投げず False を返す。"""
        with self._lock:
            try:
                self._ensure_output_exists()
                wb = openpyxl.load_workbook(self._output_path)
                ws = wb.worksheets[0]
                header_row, col_map = self._detect_header(ws)
                if header_row is None or "受付番号" not in col_map:
                    logger.warning(
                        "sheet_exporter: 見出し行が見つかりません。ticket_id=%s", ticket.ticket_id
                    )
                    return False
                col_map = self._ensure_extra_headers(ws, header_row, col_map)
                id_col = col_map["受付番号"]
                row_num = self._find_row(ws, header_row, id_col, ticket.ticket_id)
                if row_num is None:
                    row_num = self._find_empty_row(ws, header_row, id_col)
                self._write_row(ws, row_num, col_map, ticket)
                self._ensure_capacity(wb, ws, row_num)
                self._save_atomic(wb)
                return True
            except PermissionError:
                logger.error(
                    "sheet_exporter: ファイルが開かれていて保存できません。ticket_id=%s",
                    ticket.ticket_id,
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "sheet_exporter: 書き込みエラー (%s)。ticket_id=%s",
                    type(exc).__name__,
                    ticket.ticket_id,
                )
            return False

    def rebuild(self, tickets: list[Ticket]) -> bool:
        """テンプレートから出力ファイルを作り直し、全チケットを古い順に書き込む。"""
        with self._lock:
            try:
                wb = self._build_workbook(tickets)
                if wb is None:
                    return False
                self._save_atomic(wb)
                return True
            except PermissionError:
                logger.error("sheet_exporter: rebuild: ファイルが開かれていて保存できません。")
            except Exception as exc:  # noqa: BLE001
                logger.error("sheet_exporter: rebuild エラー (%s)。", type(exc).__name__)
            return False

    def to_bytes(self, tickets: list[Ticket]) -> bytes:
        """全チケットを書いたブックをメモリ上で作って返す（ダウンロード用。ファイルは触らない）。"""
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
        return getattr(ticket, key, None)

    def _ensure_output_exists(self) -> None:
        """出力ファイルがなければテンプレートをコピーして初期化する。"""
        if self._output_path.exists():
            return
        wb = openpyxl.load_workbook(self._template_path)
        ws = wb.worksheets[0]
        header_row, col_map = self._detect_header(ws)
        if header_row is not None:
            # テンプレートに入っているサンプル行は消す（書式・入力規則は残す）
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
        """「初回返信期限」「初回返信日時」の見出しがなければ右端に足す（書式は左隣を写す）。"""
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
    def _find_empty_row(ws: Any, header_row: int, id_col: int) -> int:
        """「受付番号」列が空の最初のデータ行。すべて埋まっていれば最終行の次。"""
        for row in ws.iter_rows(min_row=header_row + 1, min_col=id_col, max_col=id_col):
            cell = row[0]
            if cell.value is None or str(cell.value).strip() == "":
                return int(cell.row)
        return int(ws.max_row) + 1

    def _write_row(self, ws: Any, row_num: int, col_map: dict[str, int], ticket: Ticket) -> None:
        """指定行にチケットの各項目を書く。空になった項目はセルも空にする。"""
        for header_name, key in _HEADER_TO_FIELD.items():
            col = col_map.get(header_name)
            if col is None:
                continue
            ws.cell(row=row_num, column=col).value = self._cell_value(ticket, key)

    @staticmethod
    def _ensure_capacity(wb: Any, ws: Any, last_row: int) -> None:
        """入力規則（プルダウン）と集計式の参照範囲が last_row を含むように広げる。"""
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
