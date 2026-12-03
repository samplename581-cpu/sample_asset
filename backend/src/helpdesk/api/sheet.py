from __future__ import annotations

from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from helpdesk.domain.errors import ConflictError, NotFoundError
from helpdesk.domain.models import Ticket

router = APIRouter(prefix="/sheet", tags=["sheet"])

_JST = ZoneInfo("Asia/Tokyo")
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RebuildResponse(BaseModel):
    rows: int
    output_path: str


@router.get("/download")
def download_sheet(request: Request) -> Response:
    tickets = request.app.state.ticket_repository.all_tickets()
    data = request.app.state.sheet_exporter.to_bytes(tickets)
    name = f"問い合わせ管理シート_{datetime.now(_JST):%Y%m%d_%H%M}.xlsx"
    return Response(
        content=data,
        media_type=_XLSX,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


@router.post("/rebuild", response_model=RebuildResponse)
def rebuild_sheet(request: Request) -> RebuildResponse:
    tickets = request.app.state.ticket_repository.all_tickets()
    exporter = request.app.state.sheet_exporter
    if not exporter.rebuild(tickets):
        raise ConflictError(
            "管理シートを作り直せませんでした。出力ファイルを Excel で開いている場合は閉じてから再実行してください。"
        )
    return RebuildResponse(rows=len(tickets), output_path=str(exporter.output_path))


class SheetRows(BaseModel):
    headers: list[str]
    rows: list[list[str]]
    pending_ids: list[str]
    output_path: str
    read_at: str


@router.get("/rows", response_model=SheetRows)
def sheet_rows(request: Request) -> SheetRows:
    exporter = request.app.state.sheet_exporter
    try:
        headers, rows = exporter.read_rows()
    except OSError as exc:
        raise ConflictError("管理シートを読み込めませんでした。少し待ってから再度お試しください。") from exc
    return SheetRows(
        headers=headers,
        rows=rows,
        pending_ids=exporter.pending_ids,
        output_path=str(exporter.output_path),
        read_at=f"{datetime.now(_JST):%Y/%m/%d %H:%M:%S}",
    )


class SheetStatus(BaseModel):
    pending: int
    output_path: str


@router.get("/status", response_model=SheetStatus)
def sheet_status(request: Request) -> SheetStatus:
    repo = request.app.state.ticket_repository
    exporter = request.app.state.sheet_exporter

    def load(tid: str) -> Ticket | None:
        try:
            return repo.get_ticket(tid)  # type: ignore[no-any-return]
        except NotFoundError:
            return None

    exporter.flush_pending(load)
    return SheetStatus(pending=exporter.pending_count, output_path=str(exporter.output_path))
