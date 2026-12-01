"""reports.py — 問い合わせ集計API。"""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

router = APIRouter(prefix="/reports", tags=["reports"])


class SummaryItem(BaseModel):
    label: str
    count: int


class ReportSummary(BaseModel):
    year: int
    month: int
    total: int
    by_category: list[SummaryItem]
    by_product: list[SummaryItem]
    by_assigned_team: list[SummaryItem]
    by_inquiry_type: list[SummaryItem]


@router.get("/summary", response_model=ReportSummary)
def get_summary(
    request: Request,
    year: int = Query(..., ge=2000, le=2100, description="集計する年"),
    month: int = Query(..., ge=1, le=12, description="集計する月（1〜12）"),
) -> ReportSummary:
    """指定した年月のチケットをカテゴリ・商品名・担当チーム・問い合わせ種別で集計する。"""
    repo = request.app.state.ticket_repository
    # 全件取得（全ページ）
    all_tickets = []
    cursor = None
    while True:
        page = repo.list_tickets(limit=100, cursor=cursor)
        all_tickets.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            break

    # 指定年月でフィルタ（created_at のローカル時刻ベース）
    def _in_month(ticket: object) -> bool:
        dt: datetime = ticket.created_at  # type: ignore[attr-defined]
        local = dt.astimezone()
        return local.year == year and local.month == month

    target = [t for t in all_tickets if _in_month(t)]

    def _rank(values: list[str | None]) -> list[SummaryItem]:
        c: Counter[str] = Counter(v for v in values if v)
        return [SummaryItem(label=label, count=cnt) for label, cnt in c.most_common()]

    return ReportSummary(
        year=year,
        month=month,
        total=len(target),
        by_category=_rank([t.category for t in target]),  # type: ignore[attr-defined]
        by_product=_rank([t.product_name for t in target]),  # type: ignore[attr-defined]
        by_assigned_team=_rank([t.assigned_team for t in target]),  # type: ignore[attr-defined]
        by_inquiry_type=_rank([t.inquiry_type for t in target]),  # type: ignore[attr-defined]
    )
