import logging
from typing import Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from pydantic import BaseModel

from helpdesk.api.masters import read_master
from helpdesk.config import Settings, get_settings
from helpdesk.domain.errors import NotFoundError, ProviderError, ValidationError
from helpdesk.domain.models import Ticket, TicketCreate, TicketPage, TicketUpdate
from helpdesk.services.ticket_service import TicketService

_TICKET_ID_PATH = Path(
    ...,
    pattern=r"^[A-Z0-9][A-Z0-9_-]{2,39}$",
    description="Ticket ID (e.g. DEV-001, TKT-00000001)",
)

logger = logging.getLogger("helpdesk.api.tickets")

router = APIRouter(prefix="/tickets", tags=["tickets"])


def get_ticket_service(request: Request) -> TicketService:
    repo = request.app.state.ticket_repository
    return TicketService(repo)


@router.get("", response_model=TicketPage)
def list_tickets(
    request: Request,
    status: str | None = Query(None, max_length=40),
    category: str | None = Query(None, max_length=40),
    assigned_team: str | None = Query(None, max_length=80),
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = Query(None, max_length=500),
) -> TicketPage:
    service = get_ticket_service(request)
    return service.list_tickets(
        status=status,
        category=category,
        assigned_team=assigned_team,
        limit=limit,
        cursor=cursor,
    )


@router.post("", response_model=Ticket, status_code=status.HTTP_201_CREATED)
def create_ticket(
    data: TicketCreate,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> Ticket:
    # inquiry_type は Master の allow-list に含まれる値だけを受け付ける
    try:
        allowed = {item.get("inquiry_type_name") for item in read_master(settings, "inquiry-types")}
    except NotFoundError as exc:
        raise ValidationError("inquiry-types master is unavailable") from exc
    if data.inquiry_type not in allowed:
        raise ValidationError("Unknown inquiry_type")

    service = get_ticket_service(request)
    ticket = service.create_ticket(data)
    response.headers["Location"] = f"{request.url.path}/{ticket.ticket_id}"
    return ticket


@router.get("/{ticket_id}", response_model=Ticket)
def get_ticket(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
) -> Ticket:
    service = get_ticket_service(request)
    return service.get_ticket(ticket_id)


@router.patch("/{ticket_id}", response_model=Ticket)
def update_ticket(
    data: TicketUpdate,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    content_type: str | None = Header(None),
) -> Ticket:
    # Accept application/merge-patch+json or application/json
    service = get_ticket_service(request)
    return service.update_ticket(ticket_id, data)


# スプシへ書き戻してよい項目（担当者が確定した分類とステータスだけ）
_SHEET_WRITABLE_FIELDS = ("category", "priority", "handling_type", "assigned_team", "faq_id", "status")


class SheetPushResult(BaseModel):
    """スプシへの書き戻し結果。disabled はスプシ連携が未設定。"""

    result: Literal["updated", "not_found", "disabled"]
    written: list[str] = []
    rejected: list[str] = []


@router.post("/{ticket_id}/sheet", response_model=SheetPushResult)
def push_ticket_to_sheet(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
) -> SheetPushResult:
    """担当者が確定した分類・ステータスを、メール転記スプシの同じ受付番号の行へ書き戻す。"""
    ticket = get_ticket_service(request).get_ticket(ticket_id)
    push = getattr(request.app.state, "sheet_push", None)  # スプシ連携が未設定なら None
    if push is None:
        return SheetPushResult(result="disabled")
    # 空の項目は送らない（スプシで人が入れた値を消さないため）
    fields = {k: v for k in _SHEET_WRITABLE_FIELDS if (v := getattr(ticket, k))}
    fields["notes"] = ticket.notes or ""  # 備考は空でも送り、スプシ側も消す
    try:
        res = push(ticket_id, fields)
    except Exception as exc:
        logger.error("Sheet push failed: error_type=%s", exc.__class__.__name__)
        raise ProviderError("スプシへの反映に失敗しました") from exc
    return SheetPushResult(**res)
