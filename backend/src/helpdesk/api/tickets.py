import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status

from helpdesk.api.masters import read_master
from helpdesk.config import Settings, get_settings
from helpdesk.domain.business_calendar import compute_due_at, deadline_status
from helpdesk.domain.errors import NotFoundError, ValidationError
from helpdesk.domain.handoff_template import render_handoff_draft, render_handoff_memo
from helpdesk.domain.models import (
    FirstResponseCreate,
    HandoffDraftResponse,
    HandoffMemoResponse,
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


def _to_ticket_response(ticket: Ticket, settings: Settings) -> TicketResponse:
    now = datetime.now(UTC)
    due = compute_due_at(ticket.created_at, ticket.priority, settings)
    ds = deadline_status(due, ticket.first_response_at, now, settings)
    if ds in ("ok", "warning", "overdue") and ticket.status == "完了":
        ds = "closed"  # 返信の記録はないが完了済み（導入前のデータなど）。期限の警告は出さない
    return TicketResponse(**ticket.model_dump(), due_at=due, deadline_status=ds)


def sync_sheet(request: Request, ticket: Ticket) -> None:
    """管理シート（Excel）へ反映する。失敗してもチケットの保存は取り消さない。

    失敗したときは「Excel を再出力」（POST /sheet/rebuild）で追いつける。
    """
    exporter = getattr(request.app.state, "sheet_exporter", None)
    if exporter is None:
        return
    try:
        exporter.upsert_ticket(ticket)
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
        items=[_to_ticket_response(t, settings) for t in page.items],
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
    sync_sheet(request, ticket)  # 手作業の転記をなくす（ベストエフォート）
    return ticket


@router.get("/{ticket_id}", response_model=TicketResponse)
def get_ticket(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> TicketResponse:
    service = get_ticket_service(request)
    return _to_ticket_response(service.get_ticket(ticket_id), settings)


@router.patch("/{ticket_id}", response_model=TicketResponse)
def update_ticket(
    data: TicketUpdate,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    content_type: str | None = Header(None),
    settings: Settings = Depends(get_settings),
) -> TicketResponse:
    """担当者が確定した判定・ステータスを保存する。version が古いと 409（同時編集の防止）。"""
    service = get_ticket_service(request)
    updated = service.update_ticket(ticket_id, data)
    sync_sheet(request, updated)
    return _to_ticket_response(updated, settings)


@router.get("/{ticket_id}/assist", response_model=TicketAssistResponse)
def get_assist(request: Request, ticket_id: str = _TICKET_ID_PATH) -> TicketAssistResponse:
    """判定の案（過去の類似事例・分類基準表）・注文情報・FAQ 候補・不足情報を返す。

    LLM は使わない。すべて案であり、確定は担当者が PATCH で行う。
    """
    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)
    assist_service = request.app.state.assist_service
    result: TicketAssistResponse = assist_service.assist(ticket)
    return result


@router.get("/{ticket_id}/handoff-draft", response_model=HandoffDraftResponse)
def get_handoff_draft(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> HandoffDraftResponse:
    """お客様への一次返信（「担当部署から○日までにご連絡します」）の下書き。"""
    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)
    return render_handoff_draft(ticket, datetime.now(UTC), settings)


@router.get("/{ticket_id}/handoff-memo", response_model=HandoffMemoResponse)
def get_handoff_memo(
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> HandoffMemoResponse:
    """専門部署への引き継ぎメモ（社内向け）の下書き。送信はしない。"""
    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)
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
    """アプリの外（メールソフトなど）で返信したときに、初回返信の時刻を記録する。"""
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
    sync_sheet(request, updated)
    return _to_ticket_response(updated, settings)


@router.post("/{ticket_id}/reply", response_model=ReplyResponse, status_code=status.HTTP_200_OK)
def reply_ticket(
    data: ReplyRequest,
    request: Request,
    ticket_id: str = _TICKET_ID_PATH,
    settings: Settings = Depends(get_settings),
) -> ReplyResponse:
    """担当者が確認した返信文を送り、返信の時刻を自動で記録する。

    - 担当者がボタンを押したときだけ動く（AI が自動で送ることはない。ゲート G3）。
    - SMTP が設定されていなければメールは送らず、記録だけ行う（研修の Mock 環境）。
    - 初回返信が未記録なら、この返信を初回返信として記録する（お客様 FB「自動で記録してほしい」）。
    """
    service = get_ticket_service(request)
    ticket = service.get_ticket(ticket_id)

    email_service = EmailService(settings)
    delivery = "outbox"
    if email_service.is_configured:
        if not ticket.customer_email:
            raise ValidationError("このチケットにはお客様のメールアドレスが登録されていません")
        email_service.send_reply(to_address=ticket.customer_email, subject=data.subject, body=data.body)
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
    sync_sheet(request, updated)
    return ReplyResponse(
        ticket=_to_ticket_response(updated, settings),
        delivery=delivery,  # type: ignore[arg-type]
        first_response_recorded=first,
    )
