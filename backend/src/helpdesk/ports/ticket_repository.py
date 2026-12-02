from datetime import datetime
from typing import Literal, Protocol

from helpdesk.domain.models import (
    CustomerMessage,
    InternalMessage,
    ResponseRecord,
    Ticket,
    TicketCreate,
    TicketPage,
    TicketUpdate,
)


class TicketRepository(Protocol):
    def list_tickets(
        self,
        status: str | None = None,
        category: str | None = None,
        assigned_team: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> TicketPage: ...

    def get_ticket(self, ticket_id: str) -> Ticket: ...
    def create_ticket(self, data: TicketCreate) -> Ticket: ...
    def update_ticket(self, ticket_id: str, data: TicketUpdate) -> Ticket: ...
    def record_first_response(
        self,
        ticket_id: str,
        response_type: Literal["一次返信", "回答"],
        responded_at: datetime,
    ) -> Ticket: ...
    def record_response(self, ticket_id: str, record: ResponseRecord) -> tuple[Ticket, bool]: ...
    def record_internal_message(self, ticket_id: str, message: InternalMessage) -> Ticket: ...
    def add_customer_message(self, ticket_id: str, message: CustomerMessage) -> Ticket: ...
    def all_tickets(self) -> list[Ticket]: ...
