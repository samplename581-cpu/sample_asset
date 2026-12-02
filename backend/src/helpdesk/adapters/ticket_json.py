import base64
import json
import os
import shutil
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from helpdesk.domain.errors import ConflictError, NotFoundError
from helpdesk.domain.models import (
    CustomerMessage,
    InternalMessage,
    ResponseRecord,
    Ticket,
    TicketCreate,
    TicketPage,
    TicketUpdate,
    build_ticket_title,
)

_JST = ZoneInfo("Asia/Tokyo")


class JsonTicketRepository:
    """JSON-based repository implementing TicketRepository port with in-memory caching and atomic file writes."""

    def __init__(
        self,
        seed_data_dir: str = "./data/seed",
        runtime_data_dir: str = "./data/runtime",
        seed_file_name: str = "tickets.json",
    ) -> None:
        self.seed_file = Path(seed_data_dir) / seed_file_name
        self.runtime_dir = Path(runtime_data_dir)
        self.runtime_file = self.runtime_dir / "tickets.json"
        self._tickets: dict[str, Ticket] = {}
        # 受付番号の排他的な採番と JSON 書込みを直列化する
        self._lock = threading.RLock()
        self._init_storage()

    def _init_storage(self) -> None:
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        if not self.runtime_file.exists():
            if self.seed_file.exists():
                shutil.copyfile(self.seed_file, self.runtime_file)
            else:
                self.runtime_file.write_text("[]", encoding="utf-8")
        self._load()

    def _load(self) -> None:
        if not self.runtime_file.exists():
            self._tickets = {}
            return
        content = self.runtime_file.read_text(encoding="utf-8")
        if not content.strip():
            self._tickets = {}
            return
        raw_items = json.loads(content)
        self._tickets = {item["ticket_id"]: Ticket.model_validate(item) for item in raw_items}

    def _save_atomic(self) -> None:
        items = [ticket.model_dump(mode="json") for ticket in self._tickets.values()]
        payload = json.dumps(items, ensure_ascii=False, indent=2)

        # Write to temporary file in the same directory, then atomic rename
        with tempfile.NamedTemporaryFile(
            "w", dir=self.runtime_dir, delete=False, encoding="utf-8"
        ) as tf:
            tf.write(payload)
            temp_name = tf.name

        os.replace(temp_name, self.runtime_file)

    @staticmethod
    def _encode_cursor(index: int) -> str:
        return base64.urlsafe_b64encode(str(index).encode("utf-8")).decode("utf-8")

    @staticmethod
    def _decode_cursor(cursor: str) -> int:
        try:
            decoded = base64.urlsafe_b64decode(cursor.encode("utf-8")).decode("utf-8")
            return int(decoded)
        except Exception:
            return 0

    def list_tickets(
        self,
        status: str | None = None,
        category: str | None = None,
        assigned_team: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> TicketPage:
        # Filter
        filtered = [
            t
            for t in self._tickets.values()
            if (status is None or t.status == status)
            and (category is None or t.category == category)
            and (assigned_team is None or t.assigned_team == assigned_team)
        ]

        # Sort: created_at desc, ticket_id asc
        sorted_tickets = sorted(
            filtered,
            key=lambda t: (-t.created_at.timestamp(), t.ticket_id),
        )

        offset = 0
        if cursor:
            offset = self._decode_cursor(cursor)

        page_items = sorted_tickets[offset : offset + limit]
        next_offset = offset + limit
        next_cursor = (
            self._encode_cursor(next_offset) if next_offset < len(sorted_tickets) else None
        )

        return TicketPage(items=page_items, next_cursor=next_cursor)

    def get_ticket(self, ticket_id: str) -> Ticket:
        if ticket_id not in self._tickets:
            raise NotFoundError(f"Ticket with ID '{ticket_id}' not found")
        return self._tickets[ticket_id]

    def _generate_next_ticket_id(self, created_at: datetime) -> str:
        prefix = "Q" + created_at.astimezone(_JST).strftime("%m%d") + "-"
        max_num = 0
        for tid in self._tickets.keys():
            if tid.startswith(prefix):
                num_part = tid[len(prefix) :]
                if num_part.isdigit():
                    max_num = max(max_num, int(num_part))
        return f"{prefix}{max_num + 1:02d}"

    def create_ticket(self, data: TicketCreate) -> Ticket:
        with self._lock:
            now = datetime.now(UTC)
            ticket_id = self._generate_next_ticket_id(now)
            ticket = Ticket.model_validate(
                {
                    "ticket_id": ticket_id,
                    "title": build_ticket_title(data.product_name, data.description),
                    "description": data.description,
                    "created_at": now,
                    "customer_name": data.customer_name,
                    "customer_email": data.customer_email,
                    "order_number": data.order_number,
                    "product_name": data.product_name,
                    "inquiry_type": data.inquiry_type,
                    "status": "未対応",
                    "has_attachment": data.has_attachment,
                    "version": 1,
                }
            )
            self._tickets[ticket_id] = ticket
            self._save_atomic()
            return ticket

    def update_ticket(self, ticket_id: str, data: TicketUpdate) -> Ticket:
        with self._lock:
            current = self.get_ticket(ticket_id)
            if current.version != data.version:
                raise ConflictError(
                    f"Version conflict on ticket '{ticket_id}': expected {data.version}, but current version is {current.version}"
                )

            update_dict = data.model_dump(exclude_unset=True)
            # version in update_dict is the input version, which will be incremented
            update_dict.pop("version", None)

            current_data = current.model_dump()
            current_data.update(update_dict)
            current_data["version"] = current.version + 1

            updated = Ticket.model_validate(current_data)
            self._tickets[ticket_id] = updated
            self._save_atomic()
            return updated

    def record_first_response(
        self,
        ticket_id: str,
        response_type: Literal["一次返信", "回答"],
        responded_at: datetime,
    ) -> Ticket:
        with self._lock:
            ticket = self._tickets.get(ticket_id)
            if ticket is None:
                raise NotFoundError(ticket_id)
            if ticket.first_response_at is not None:
                raise ConflictError(f"{ticket_id} にはすでに初回返信が記録されています")
            record = ResponseRecord(
                sent_at=responded_at, response_type=response_type, channel="アプリ外で送信"
            )
            updated = ticket.model_copy(update={
                "first_response_at": responded_at,
                "first_response_type": response_type,
                "responses": [*ticket.responses, record],
                "version": ticket.version + 1,
            })
            self._tickets[ticket_id] = updated
            self._save_atomic()
            return updated

    def record_response(self, ticket_id: str, record: ResponseRecord) -> tuple[Ticket, bool]:
        with self._lock:
            ticket = self._tickets.get(ticket_id)
            if ticket is None:
                raise NotFoundError(ticket_id)
            update: dict[str, object] = {
                "responses": [*ticket.responses, record],
                "version": ticket.version + 1,
            }
            first = ticket.first_response_at is None
            if first:
                update["first_response_at"] = record.sent_at
                update["first_response_type"] = record.response_type
            updated = ticket.model_copy(update=update)
            self._tickets[ticket_id] = updated
            self._save_atomic()
            return updated, first

    def record_internal_message(self, ticket_id: str, message: InternalMessage) -> Ticket:
        with self._lock:
            ticket = self._tickets.get(ticket_id)
            if ticket is None:
                raise NotFoundError(ticket_id)
            update: dict[str, object] = {
                "internal_messages": [*ticket.internal_messages, message],
                "version": ticket.version + 1,
            }
            if ticket.status == "未対応":
                update["status"] = "対応中"
            updated = ticket.model_copy(update=update)
            self._tickets[ticket_id] = updated
            self._save_atomic()
            return updated

    def add_customer_message(self, ticket_id: str, message: CustomerMessage) -> Ticket:
        with self._lock:
            ticket = self._tickets.get(ticket_id)
            if ticket is None:
                raise NotFoundError(ticket_id)
            updated = ticket.model_copy(update={
                "customer_messages": [*ticket.customer_messages, message],
                "status": "未対応",
                "version": ticket.version + 1,
            })
            self._tickets[ticket_id] = updated
            self._save_atomic()
            return updated

    def all_tickets(self) -> list[Ticket]:
        with self._lock:
            return sorted(self._tickets.values(), key=lambda t: (t.created_at, t.ticket_id))
