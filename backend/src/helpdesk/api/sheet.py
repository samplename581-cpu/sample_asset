"""問い合わせ管理シート（Excel）の出力。

- GET  /sheet/download : 今の内容で作ったブックをダウンロードする（出力ファイルは触らない）。
  Excel で出力ファイルを開いたままでも使えるので、デモや他部署への共有に向く。
- POST /sheet/rebuild  : 出力ファイルを全件から作り直す（Excel を開いていて反映できなかったときの復旧）。
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from helpdesk.domain.errors import ConflictError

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
