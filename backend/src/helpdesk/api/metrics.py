"""GET /metrics/response-time — FRT / SL 集計エンドポイント。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request

from helpdesk.config import Settings, get_settings
from helpdesk.domain.business_calendar import add_business_time, compute_due_at
from helpdesk.domain.models import ByResponseTypeMetrics, ResponseTimeMetrics, Ticket

router = APIRouter(prefix="/metrics", tags=["metrics"])


def _compute_metrics(tickets: list[Ticket], now: datetime, settings: Settings) -> ResponseTimeMetrics:
    """純粋な集計ロジック（テストから直接呼べるよう関数として切り出す）。"""
    total = len(tickets)
    frt_minutes_list: list[float] = []
    sl_met = 0
    overdue_open = 0

    # by_response_type は常に両キーを持つ
    by_type: dict[str, list[float]] = {"一次返信": [], "回答": []}

    for ticket in tickets:
        if ticket.first_response_at is not None:
            frt_min = (ticket.first_response_at - ticket.created_at).total_seconds() / 60
            frt_minutes_list.append(frt_min)

            # SL 判定：1 営業日以内
            sl_deadline = add_business_time(
                ticket.created_at, 1, settings
            )
            if ticket.first_response_at <= sl_deadline:
                sl_met += 1

            # by_response_type 集計
            rtype = ticket.first_response_type
            if rtype is not None and rtype in by_type:
                by_type[rtype].append(frt_min)
        elif ticket.status != "完了":
            # 未返信で期限超過（完了済みは数えない）
            due_at = compute_due_at(ticket.created_at, ticket.priority, settings)
            if now > due_at:
                overdue_open += 1

    responded = len(frt_minutes_list)

    # 人の修正率: アプリから送った返信のうち、下書きを書き換えてから送った割合
    judged = [r.edited for t in tickets for r in t.responses if r.edited is not None]
    edited_rate = sum(1 for e in judged if e) / len(judged) if judged else None

    if responded == 0:
        frt_avg = None
        frt_median = None
        sl_rate = None
    else:
        frt_avg = sum(frt_minutes_list) / responded
        sorted_frt = sorted(frt_minutes_list)
        n = len(sorted_frt)
        if n % 2 == 1:
            frt_median = sorted_frt[n // 2]
        else:
            frt_median = (sorted_frt[n // 2 - 1] + sorted_frt[n // 2]) / 2
        sl_rate = sl_met / responded

    by_response_type: dict[str, ByResponseTypeMetrics] = {}
    for rt_key, mins in by_type.items():
        cnt = len(mins)
        avg = sum(mins) / cnt if cnt > 0 else None
        by_response_type[rt_key] = ByResponseTypeMetrics(count=cnt, frt_avg_minutes=avg)

    return ResponseTimeMetrics(
        total=total,
        responded=responded,
        frt_avg_minutes=frt_avg,
        frt_median_minutes=frt_median,
        sl_rate=sl_rate,
        overdue_open=overdue_open,
        by_response_type=by_response_type,
        replies_from_app=sum(1 for t in tickets for r in t.responses if r.channel == "アプリから送信"),
        draft_edited_rate=edited_rate,
    )


@router.get("/response-time", response_model=ResponseTimeMetrics)
def get_response_time_metrics(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ResponseTimeMetrics:
    tickets = request.app.state.ticket_repository.all_tickets()
    return _compute_metrics(tickets, datetime.now(UTC), settings)
