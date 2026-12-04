import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from pydantic import BaseModel

from helpdesk.api.masters import read_master
from helpdesk.config import Settings, get_settings
from helpdesk.domain.business_calendar import compute_due_at, deadline_status
from helpdesk.domain.errors import NotFoundError, ValidationError
from helpdesk.domain.followup_link import append_followup_footer, followup_url
from helpdesk.domain.handoff_template import render_handoff_draft, render_handoff_memo
from helpdesk.domain.models import (
    CustomerMessage,
    CustomerMessageRequest,
    FirstResponseCreate,
    HandoffDraftResponse,
    HandoffMemoResponse,
    InternalMessage,
    InternalMessageRequest,
    InternalMessageResponse,
    ReplyRequest,
    ReplyResponse,
    ResponseRecord,
    Ticket,
    TicketAssistResponse,
    TicketCreate,
    TicketResponse,
    TicketResponsePage,
    TicketUpdate,
)
from helpdesk.services.email_service import EmailService
from helpdesk.services.ticket_service import TicketService

logger = logging.getLogger(__name__)

_TICKET_ID_PATH = Path(
    ...,
    pattern=r"^[A-Z0-9][A-Z0-9_-]{2,39}$",
    description="受付番号（例: Q1201-03）",
)

router = APIRouter(prefix="/tickets", tags=["tickets"])


def get_ticket_service(request: Request) -> TicketService:
    repo = request.app.state.ticket_repository
    return TicketService(repo)


def _to_ticket_response(ticket: Ticket, settings: Settings, request: Request | None = None) -> TicketResponse:
    now = datetime.now(UTC)
    suggested_category = suggested_priority = None
    assist_service = getattr(request.app.state, "assist_service", None) if request is not None else None
    if assist_service is not None and (ticket.category is None or ticket.priority is None):
        suggested_category, suggested_priority = assist_service.quick_suggest(ticket)
    effective_priority = ticket.priority or suggested_priority
    awaiting = awaiting_reply_since(ticket)
    if awaiting is not None:
        due = compute_due_at(awaiting, effective_priority, settings)
        ds = deadline_status(due, None, now, settings)
    else:
        due = compute_due_at(ticket.created_at, effective_priority, settings)
        ds = deadline_status(due, ticket.first_response_at, now, settings)
        if ds in ("ok", "warning", "overdue") and ticket.status == "完了":
            ds = "closed"
    return TicketResponse(
        **ticket.model_dump(),
        due_at=due,
        deadline_status=ds,
        suggested_category=suggested_category if ticket.category is None else None,
        suggested_priority=suggested_priority if ticket.priority is None else None,
        awaiting_reply_since=awaiting,
    )


def awaiting_reply_since(ticket: Ticket) -> datetime | None:
    if not ticket.customer_messages:
        return None
    latest = max(m.received_at for m in ticket.customer_messages)
    replies = [r.sent_at for r in ticket.responses]
    if ticket.first_response_at is not None:
        replies.append(ticket.first_response_at)
    if replies and max(replies) >= latest:
        return None
    return latest


def sync_sheet(request: Request, ticket: Ticket, previous: Ticket | None = None) -> None:
    exporter = getattr(request.app.state, "sheet_exporter", None)
    if exporter is None:
        return
    try:
        exporter.upsert_ticket(ticket, previous)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "sheet_exporter: 反映に失敗しました (%s)。ticket_id=%s",
            type(exc).__name__,
            ticket.ticket_id,
        )


@router.get("", response_model=TicketResponsePage)
def list_tickets(
    request: Request,
    status: str | None = Query(None, max_length=40),
    category: str | None = Query(None, max_length=40),
    assigned_team: str | None = Query(None, max_length=80),
    limit: int = Query(20, ge=1, le=500),
    cursor: str | None = Query(None, max_length=500),
    settings: Settings = Depends(get_settings),
) -> TicketResponsePage:
    service = get_ticket_service(request)
    page = service.list_tickets(
        status=status,
        category=category,
        assigned_team=assigned_team,
        limit=limit,
        cursor=cursor,
    )
    return TicketResponsePage(
        items=[_to_ticket_response(t, settings, request) for t in page.items],
        next_cursor=page.next_cursor,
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
    sync_sheet(request, ticket)
    return ticket


@router.get("/{ticket_id}", response_model=TicketResponse)
def get_ticket(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> TicketResponse:
    service = get_ticket_service(request)
    return _to_ticket_response(service.get_ticket(ticket_id), settings, request)


@router.patch("/{ticket_id}", response_model=TicketResponse)
def update_ticket(
    data: TicketUpdate,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    content_type: str | None = Header(None),
    settings: Settings = Depends(get_settings),
) -> TicketResponse:
    service = get_ticket_service(request)
    previous = service.get_ticket(ticket_id)
    updated = service.update_ticket(ticket_id, data)
    sync_sheet(request, updated, previous)
    return _to_ticket_response(updated, settings, request)


@router.get("/{ticket_id}/assist", response_model=TicketAssistResponse)
def get_assist(request: Request, ticket_id: str = _TICKET_ID_PATH) -> TicketAssistResponse:
    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)
    assist_service = request.app.state.assist_service
    result: TicketAssistResponse = assist_service.assist(ticket)
    return result


def _with_overrides(
    ticket: Ticket,
    priority: str | None,
    assigned_team: str | None,
    category: str | None,
) -> Ticket:
    update = {
        k: v
        for k, v in (("priority", priority), ("assigned_team", assigned_team), ("category", category))
        if v
    }
    return ticket.model_copy(update=update) if update else ticket


@router.get("/{ticket_id}/handoff-draft", response_model=HandoffDraftResponse)
def get_handoff_draft(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    priority: str | None = Query(None, max_length=40),
    assigned_team: str | None = Query(None, max_length=80),
    category: str | None = Query(None, max_length=40),
    settings: Settings = Depends(get_settings),
) -> HandoffDraftResponse:
    service = get_ticket_service(request)
    ticket = _with_overrides(service.get_ticket(ticket_id), priority, assigned_team, category)
    return render_handoff_draft(ticket, datetime.now(UTC), settings)


@router.get("/{ticket_id}/handoff-memo", response_model=HandoffMemoResponse)
def get_handoff_memo(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    priority: str | None = Query(None, max_length=40),
    assigned_team: str | None = Query(None, max_length=80),
    category: str | None = Query(None, max_length=40),
    team: str | None = Query(None, max_length=80),
    settings: Settings = Depends(get_settings),
) -> HandoffMemoResponse:
    service = get_ticket_service(request)
    ticket = _with_overrides(service.get_ticket(ticket_id), priority, team or assigned_team, category)
    due = compute_due_at(ticket.created_at, ticket.priority, settings)
    order = request.app.state.order_book.get(ticket.order_number)
    return render_handoff_memo(ticket, due, order)


@router.post(
    "/{ticket_id}/first-response",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_first_response(
    data: FirstResponseCreate,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> TicketResponse:
    now = datetime.now(UTC)
    responded_at = data.responded_at if data.responded_at is not None else now

    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)

    if responded_at > now:
        raise ValidationError("responded_at は現在時刻より未来にできません")
    if responded_at < ticket.created_at:
        raise ValidationError("responded_at はチケットの受付日時より前にできません")

    repo = request.app.state.ticket_repository
    updated = repo.record_first_response(
        ticket_id=ticket_id,
        response_type=data.response_type,
        responded_at=responded_at,
    )
    sync_sheet(request, updated, ticket)
    return _to_ticket_response(updated, settings, request)


@router.post("/{ticket_id}/reply", response_model=ReplyResponse, status_code=status.HTTP_200_OK)
def reply_ticket(
    data: ReplyRequest,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> ReplyResponse:
    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)

    email_service = EmailService(settings)
    delivery = "outbox"
    body = append_followup_footer(data.body, followup_url(settings, ticket_id))
    if email_service.is_configured:
        if not ticket.customer_email:
            raise ValidationError("このチケットにはお客様のメールアドレスが登録されていません")
        email_service.send_reply(to_address=ticket.customer_email, subject=data.subject, body=body)
        delivery = "smtp"

    record = ResponseRecord(
        sent_at=datetime.now(UTC),
        response_type=data.response_type,
        channel="アプリから送信",
        draft_source=data.draft_source,
        edited=data.edited,
    )
    updated, first = request.app.state.ticket_repository.record_response(ticket_id, record)
    logger.info(
        "reply recorded: ticket_id=%s delivery=%s first=%s source=%s edited=%s",
        ticket_id,
        delivery,
        first,
        data.draft_source,
        data.edited,
    )
    sync_sheet(request, updated, ticket)
    return ReplyResponse(
        ticket=_to_ticket_response(updated, settings, request),
        delivery=delivery,  # type: ignore[arg-type]
        first_response_recorded=first,
    )


class FollowupLinkResponse(BaseModel):
    url: str


@router.get("/{ticket_id}/followup-link", response_model=FollowupLinkResponse)
def get_followup_link(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> FollowupLinkResponse:
    get_ticket_service(request).get_ticket(ticket_id)
    return FollowupLinkResponse(url=followup_url(settings, ticket_id))


@router.post(
    "/{ticket_id}/internal-message",
    response_model=InternalMessageResponse,
    status_code=status.HTTP_200_OK,
)
def send_internal_message(
    data: InternalMessageRequest,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> InternalMessageResponse:
    service = get_ticket_service(request)
    previous = service.get_ticket(ticket_id)

    email_service = EmailService(settings)
    address = settings.team_email_map.get(data.to_team)
    delivery = "outbox"
    if email_service.is_configured and address:
        email_service.send_reply(to_address=address, subject=data.subject, body=data.body)
        delivery = "smtp"

    message = InternalMessage(sent_at=datetime.now(UTC), to_team=data.to_team, subject=data.subject)
    updated = request.app.state.ticket_repository.record_internal_message(ticket_id, message)
    logger.info("internal message recorded: ticket_id=%s delivery=%s", ticket_id, delivery)
    sync_sheet(request, updated, previous)
    return InternalMessageResponse(
        ticket=_to_ticket_response(updated, settings, request),
        delivery=delivery,  # type: ignore[arg-type]
    )


@router.post(
    "/{ticket_id}/customer-message",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_customer_message(
    data: CustomerMessageRequest,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> TicketResponse:
    now = datetime.now(UTC)
    received_at = data.received_at or now
    service = get_ticket_service(request)
    previous = service.get_ticket(ticket_id)
    if received_at > now:
        raise ValidationError("received_at は現在時刻より未来にできません")
    if received_at < previous.created_at:
        raise ValidationError("received_at は受付日時より前にできません")
    message = CustomerMessage(received_at=received_at, body=data.body, channel="窓口で貼り付け")
    updated = request.app.state.ticket_repository.add_customer_message(ticket_id, message)
    logger.info("customer message added: ticket_id=%s", ticket_id)
    sync_sheet(request, updated, previous)
    return _to_ticket_response(updated, settings, request)
