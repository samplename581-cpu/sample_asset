from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TICKET_ID_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,39}$")

_EMAIL_PATTERN = r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
_ORDER_NUMBER_PATTERN = r"^[A-Z0-9-]{1,40}$"
_FAQ_ID_PATTERN = r"^FAQ-[0-9]{2,4}$"


def build_ticket_title(product_name: str | None, description: str) -> str:
    """商品名と問い合わせ内容の先頭部分から互換用 title を生成する。"""
    head = " ".join(description.split())[:40]
    title = f"{product_name}: {head}" if product_name else head
    return title[:200]


ResponseType = Literal["一次返信", "回答"]
DraftSource = Literal["AI回答案", "FAQひな形", "一次返信ひな形", "手入力"]


class ResponseRecord(BaseModel):
    sent_at: datetime
    response_type: ResponseType
    channel: Literal["アプリから送信", "アプリ外で送信"]
    draft_source: DraftSource | None = None
    edited: bool | None = None


class CustomerMessage(BaseModel):
    received_at: datetime
    body: str = Field(min_length=1, max_length=10000)
    channel: str | None = Field(None, max_length=40)


class InternalMessage(BaseModel):
    sent_at: datetime
    to_team: str = Field(max_length=80)
    subject: str = Field(max_length=200)


class Ticket(BaseModel):
    ticket_id: str = Field(max_length=40)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    created_at: datetime
    # Deprecated: 業務ツール取込後の新規データでは使用しない（将来削除候補）
    requester_department: str | None = Field(
        None, max_length=100, description="Deprecated. 新規データでは使用しない"
    )
    # Sensitive: Embedding / Chroma / LLM Prompt / Log へ渡さない
    customer_name: str = Field(min_length=1, max_length=100)
    customer_email: str | None = Field(None, max_length=254, pattern=_EMAIL_PATTERN)
    order_number: str | None = Field(None, pattern=_ORDER_NUMBER_PATTERN)
    product_name: str | None = Field(None, max_length=200)
    inquiry_type: str | None = Field(None, max_length=40)
    category: str | None = Field(None, max_length=40)
    priority: str | None = Field(None, max_length=40)
    handling_type: str | None = Field(None, max_length=40)
    status: str = Field(max_length=40)
    assigned_team: str | None = Field(None, max_length=80)
    faq_id: str | None = Field(None, pattern=_FAQ_ID_PATTERN)
    notes: str | None = Field(None, max_length=4000)
    resolution: str | None = Field(None, max_length=10000)
    has_attachment: bool = False
    version: int = Field(ge=1, default=1)
    first_response_at: datetime | None = None
    first_response_type: ResponseType | None = None
    responses: list[ResponseRecord] = Field(default_factory=list)
    internal_messages: list[InternalMessage] = Field(default_factory=list)
    customer_messages: list[CustomerMessage] = Field(default_factory=list)

    @field_validator("ticket_id")
    @classmethod
    def validate_ticket_id(cls, v: str) -> str:
        if not TICKET_ID_PATTERN.match(v):
            raise ValueError(f"Invalid ticket_id pattern: {v}")
        return v


class TicketCreate(BaseModel):
    """問い合わせフォーム項目。受付番号・作成日時・ステータス・versionは Backend が生成する。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_name: str = Field(min_length=1, max_length=100)
    customer_email: str = Field(max_length=254, pattern=_EMAIL_PATTERN)
    order_number: str | None = Field(None, pattern=_ORDER_NUMBER_PATTERN)
    product_name: str | None = Field(None, max_length=200)
    inquiry_type: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=1, max_length=4000)
    has_attachment: bool = False


class TicketUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    version: int = Field(ge=1)
    category: str | None = Field(None, max_length=40)
    priority: str | None = Field(None, max_length=40)
    handling_type: str | None = Field(None, max_length=40)
    status: str | None = Field(None, max_length=40)
    assigned_team: str | None = Field(None, max_length=80)
    faq_id: str | None = Field(None, pattern=_FAQ_ID_PATTERN)
    notes: str | None = Field(None, max_length=4000)
    resolution: str | None = Field(None, max_length=10000)

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> TicketUpdate:
        updatable = {k: v for k, v in self.model_dump(exclude={"version"}).items() if v is not None}
        if not updatable:
            raise ValueError("version 以外に更新するフィールドが必要です")
        return self


class TicketPage(BaseModel):
    items: list[Ticket]
    next_cursor: str | None


class FirstResponseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    responded_at: datetime | None = None  # 省略時はサーバーの現在時刻
    response_type: ResponseType


class ReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=1, max_length=200, default="お問い合わせへの回答")
    body: str = Field(min_length=1, max_length=10000)
    response_type: ResponseType = "回答"
    draft_source: DraftSource | None = None
    edited: bool | None = None


class ReplyResponse(BaseModel):
    ticket: TicketResponse
    delivery: Literal["smtp", "outbox"]
    first_response_recorded: bool


class CustomerMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    body: str = Field(min_length=1, max_length=10000)
    received_at: datetime | None = None


class InternalMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_team: str = Field(min_length=1, max_length=80)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10000)


class InternalMessageResponse(BaseModel):
    ticket: TicketResponse
    delivery: Literal["smtp", "outbox"]


class OrderInfo(BaseModel):
    order_number: str
    ordered_on: str | None = None
    customer_name: str | None = None
    product_name: str | None = None
    product_code: str | None = None
    color: str | None = None
    quantity: int | None = None
    channel: str | None = None
    shipping_status: str | None = None
    delivery_date: str | None = None
    assembly: str | None = None
    history: list[str] = Field(default_factory=list)


class FieldSuggestion(BaseModel):
    value: str
    confidence: float = Field(ge=0, le=1)
    source: str


class AssistSuggestion(BaseModel):
    category: FieldSuggestion | None = None
    priority: FieldSuggestion | None = None
    handling_type: FieldSuggestion | None = None
    assigned_team: FieldSuggestion | None = None
    faq_id: FieldSuggestion | None = None


class SimilarCase(BaseModel):
    text: str
    count: int
    similarity: float
    category: str | None = None
    priority: str | None = None
    handling_type: str | None = None
    assigned_team: str | None = None
    faq_id: str | None = None
    notes: list[str] = Field(default_factory=list)


class RuleNoteOut(BaseModel):
    field: str
    value: str
    reason: str


class FaqCandidate(BaseModel):
    faq_id: str
    title: str
    answer: str | None
    completion_policy: str | None = None
    share: float | None = None
    reply_text: str | None = None


class TicketAssistResponse(BaseModel):
    ticket_id: str
    needs_human_confirmation: bool = True
    suggestion: AssistSuggestion
    basis_rows: int
    similar_cases: list[SimilarCase]
    rule_notes: list[RuleNoteOut]
    missing_information: list[str]
    order: OrderInfo | None = None
    order_candidates: list[OrderInfo] = Field(default_factory=list)
    faq_candidates: list[FaqCandidate]


class HandoffMemoResponse(BaseModel):
    ticket_id: str
    to_team: str
    subject: str
    body: str


class TicketResponse(Ticket):
    due_at: datetime
    deadline_status: str
    suggested_category: str | None = None
    suggested_priority: str | None = None
    awaiting_reply_since: datetime | None = None


class TicketResponsePage(BaseModel):
    items: list[TicketResponse]
    next_cursor: str | None


class MasterResponse(BaseModel):
    name: str
    items: list[dict[str, Any]]


class SearchItem(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    snippet: str = Field(max_length=1000)
    score: float = Field(ge=-1, le=1)
    source: str


class SearchResponse(BaseModel):
    query: str
    items: list[SearchItem]


class Citation(BaseModel):
    citation_id: str = Field(pattern=r"^S[1-9][0-9]*$")
    chunk_id: str
    document_id: str
    title: str
    source: str
    snippet: str = Field(max_length=1000)
    score: float = Field(ge=-1, le=1)


class DraftAnswerRequest(BaseModel):
    model_config = {"extra": "forbid"}

    ticket_id: str | None = Field(None, max_length=40)
    question: str | None = Field(None, min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=10)

    @model_validator(mode="after")
    def check_ticket_or_question(self) -> DraftAnswerRequest:
        has_ticket_id = self.ticket_id is not None
        has_question = self.question is not None
        if has_ticket_id == has_question:
            # 両方 None または両方指定はいずれも不正
            raise ValueError("ticket_id と question のどちらか一方だけを指定してください")
        return self


class DraftAnswerResponseMeta(BaseModel):
    provider: str
    model: str
    request_id: str


class ClassificationSuggestion(BaseModel):
    """LLMによる分類提案。確定値ではなく、必ず担当者が確認する。"""

    category: str | None = Field(None, max_length=40)
    priority: str | None = Field(None, max_length=40)
    handling_type: str | None = Field(None, max_length=40)
    assigned_team: str | None = Field(None, max_length=80)
    faq_id: str | None = Field(None, pattern=_FAQ_ID_PATTERN)


class DraftAnswerResponse(BaseModel):
    draft_answer: str
    citations: list[Citation]
    classification_suggestion: ClassificationSuggestion | None = None
    needs_human_confirmation: bool = True
    missing_information: list[str]
    metadata: DraftAnswerResponseMeta


class HandoffDraftResponse(BaseModel):
    ticket_id: str
    draft_text: str
    contact_by_date: str
    is_handoff: bool


class ByResponseTypeMetrics(BaseModel):
    count: int
    frt_avg_minutes: float | None


class ResponseTimeMetrics(BaseModel):
    total: int                                          # 全チケット数
    responded: int                                      # 初回返信を記録した件数
    frt_avg_minutes: float | None                       # 返信済みが0件のとき None
    frt_median_minutes: float | None                    # 返信済みが0件のとき None
    sl_rate: float | None                               # 返信済みが0件のとき None（0.0〜1.0）
    overdue_open: int                                   # 未返信で now > due_at の件数
    by_response_type: dict[str, ByResponseTypeMetrics]  # キー: "一次返信" / "回答"
    replies_from_app: int = 0
    draft_edited_rate: float | None = None


ReplyResponse.model_rebuild()
