from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from pydantic import BaseModel, Field

from helpdesk.api.masters import read_master
from helpdesk.config import Settings, get_settings
from helpdesk.domain.errors import NotFoundError, ValidationError
from helpdesk.domain.models import Ticket, TicketCreate, TicketPage, TicketUpdate
from helpdesk.services.email_service import EmailService
from helpdesk.services.ticket_service import TicketService

_TICKET_ID_PATH = Path(
    ...,
    pattern=r"^[A-Z0-9][A-Z0-9_-]{2,39}$",
    description="Ticket ID (e.g. DEV-001, TKT-00000001)",
)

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


class ReplyRequest(BaseModel):
    model_config = {"extra": "forbid"}

    subject: str = Field(min_length=1, max_length=200, default="お問い合わせへの回答")
    body: str = Field(min_length=1, max_length=10000)


class ReplyResponse(BaseModel):
    sent: bool
    to: str


@router.post("/{ticket_id}/reply", response_model=ReplyResponse, status_code=status.HTTP_200_OK)
def reply_ticket(
    data: ReplyRequest,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> ReplyResponse:
    """Send a plain-text reply email to the customer for the given ticket."""
    ticket_service = get_ticket_service(request)
    ticket = ticket_service.get_ticket(ticket_id)

    if not ticket.customer_email:
        raise ValidationError("このチケットには顧客メールアドレスが登録されていません")

    email_service = EmailService(settings)
    email_service.send_reply(
        to_address=ticket.customer_email,
        subject=data.subject,
        body=data.body,
    )
    return ReplyResponse(sent=True, to=ticket.customer_email)
