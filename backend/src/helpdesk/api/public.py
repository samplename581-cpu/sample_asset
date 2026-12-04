from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from helpdesk.api.tickets import sync_sheet
from helpdesk.config import Settings, get_settings
from helpdesk.domain.errors import NotFoundError
from helpdesk.domain.followup_link import link_secret, verify_token
from helpdesk.domain.models import CustomerMessage, Ticket

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/public", tags=["public"])

_TICKET_ID = r"^[A-Z0-9][A-Z0-9_-]{2,39}$"
_LINK_KEY_PATTERN = r"^[0-9a-f]{32}$"
_LINK_ERROR = "このページのURLが正しくないか、有効期限が切れています。お手数ですが、メールに記載のURLをもう一度お確かめください。"
CHANNEL_FORM = "追加連絡フォーム"


class FollowupInfo(BaseModel):
    ticket_id: str
    received_at: datetime
    inquiry_type: str | None
    title: str
    messages_sent: int


class FollowupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ticket_id: str = Field(pattern=_TICKET_ID)
    token: str = Field(pattern=_LINK_KEY_PATTERN)
    body: str = Field(min_length=1, max_length=5000)


class FollowupCreated(BaseModel):
    ticket_id: str
    received_at: datetime


def _verified_ticket(request: Request, settings: Settings, ticket_id: str, token: str) -> Ticket:
    if not verify_token(link_secret(settings), ticket_id, token):
        raise NotFoundError(_LINK_ERROR)
    try:
        return request.app.state.ticket_repository.get_ticket(ticket_id)  # type: ignore[no-any-return]
    except NotFoundError:
        raise NotFoundError(_LINK_ERROR) from None


@router.get("/followup", response_model=FollowupInfo)
def followup_info(
    request: Request,
    t: str = Query(pattern=_TICKET_ID),
    k: str = Query(pattern=_LINK_KEY_PATTERN),
    settings: Settings = Depends(get_settings),
) -> FollowupInfo:
    ticket = _verified_ticket(request, settings, t, k)
    return FollowupInfo(
        ticket_id=ticket.ticket_id,
        received_at=ticket.created_at,
        inquiry_type=ticket.inquiry_type,
        title=ticket.title,
        messages_sent=sum(1 for m in ticket.customer_messages if m.channel == CHANNEL_FORM),
    )


@router.post("/followup", response_model=FollowupCreated, status_code=status.HTTP_201_CREATED)
def post_followup(
    data: FollowupCreate,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> FollowupCreated:
    previous = _verified_ticket(request, settings, data.ticket_id, data.token)
    message = CustomerMessage(received_at=datetime.now(UTC), body=data.body, channel=CHANNEL_FORM)
    updated = request.app.state.ticket_repository.add_customer_message(data.ticket_id, message)
    logger.info("customer follow-up received via form: ticket_id=%s", data.ticket_id)
    sync_sheet(request, updated, previous)
    return FollowupCreated(ticket_id=updated.ticket_id, received_at=message.received_at)
