import base64
import json
import os
import shutil
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from helpdesk.domain.errors import ConflictError, NotFoundError
from helpdesk.domain.models import (
    Ticket,
    TicketCreate,
    TicketPage,
    TicketUpdate,
    build_ticket_title,
)

# スプシで手直しされたら、アプリにも反映する項目
SHEET_SYNC_FIELDS = (
    "category", "priority", "handling_type", "assigned_team", "faq_id", "status",
    "notes", "original_mail_url",
)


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

    def _generate_next_ticket_id(self) -> str:
        max_num = 0
        for tid in self._tickets.keys():
            if tid.startswith("TKT-"):
                num_part = tid[4:]
                if num_part.isdigit():
                    max_num = max(max_num, int(num_part))
        return f"TKT-{max_num + 1:08d}"

    def sync_from_sheet(self, tickets: list[Ticket]) -> tuple[int, int]:
        """スプシの行を反映し、(追加数, 更新数) を返す。

        既存チケットは分類・ステータス・備考・元メールのリンクと添付写真だけをスプシの値に合わせる（スプシを正とする）。
        本文・お客様情報は上書きしない。スプシの空欄は未入力とみなし、アプリの値を消さない。
        備考も同じ。スプシ側が書き戻しに未対応だと空欄のままなので、空欄で消すと書いた備考が失われる。
        備考を消すのはアプリで空欄にして保存したとき（スプシ側も消す）だけにする。
        """
        with self._lock:
            added = updated = 0
            for sheet in tickets:
                current = self._tickets.get(sheet.ticket_id)
                if current is None:
                    self._tickets[sheet.ticket_id] = sheet
                    added += 1
                    continue
                changes: dict[str, object] = {
                    f: getattr(sheet, f)
                    for f in SHEET_SYNC_FIELDS
                    if getattr(sheet, f) is not None and getattr(sheet, f) != getattr(current, f)
                }
                # 添付は GAS が後から書き込むため、スプシの状態に合わせ直す
                if (sheet.has_attachment, sheet.attachment_file_ids) != (
                    current.has_attachment,
                    current.attachment_file_ids,
                ):
                    changes["has_attachment"] = sheet.has_attachment
                    changes["attachment_file_ids"] = sheet.attachment_file_ids
                if changes:
                    changes["version"] = current.version + 1
                    self._tickets[sheet.ticket_id] = current.model_copy(update=changes)
                    updated += 1
            if added or updated:
                self._save_atomic()
            return added, updated

    def create_ticket(self, data: TicketCreate) -> Ticket:
        with self._lock:
            ticket_id = self._generate_next_ticket_id()
            ticket = Ticket.model_validate(
                {
                    "ticket_id": ticket_id,
                    "title": build_ticket_title(data.product_name, data.description),
                    "description": data.description,
                    "created_at": datetime.now(UTC),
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
            if "notes" in update_dict and not (update_dict["notes"] or "").strip():
                update_dict["notes"] = None  # 空欄で保存したら備考を消す

            current_data = current.model_dump()
            current_data.update(update_dict)
            current_data["version"] = current.version + 1

            updated = Ticket.model_validate(current_data)
            self._tickets[ticket_id] = updated
            self._save_atomic()
            return updated
