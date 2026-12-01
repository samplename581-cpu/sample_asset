"""一次返信の下書きテンプレート生成。LLMを使わない。

プライバシーポリシー：
  - ticket_id のみログに出す
  - 氏名・メールアドレス・問い合わせ内容・下書き文面はログに含めない
"""

from __future__ import annotations

import logging
from datetime import datetime

from helpdesk.domain.business_calendar import add_business_time
from helpdesk.domain.models import HandoffDraftResponse, Ticket

logger = logging.getLogger(__name__)

_WEEKDAY_NAMES = ["日", "月", "火", "水", "木", "金", "土"]

_TEMPLATE = """{お客様名} 様

お問い合わせいただき、ありがとうございます。
（受付番号：{受付番号}）

いただいた内容は、担当部署（{担当}）に引き継ぎました。
{連絡予定日}までに、担当部署よりご連絡いたします。
恐れ入りますが、今しばらくお待ちくださいませ。

{窓口名}"""


def _format_contact_date(dt: datetime) -> str:
    """datetime を 'm月d日（曜）' 形式の文字列に変換する。例: '1月25日（月）'"""
    weekday = _WEEKDAY_NAMES[dt.isoweekday() % 7]  # isoweekday: 月=1…日=7 → %7: 月=1…日=0
    return f"{dt.month}月{dt.day}日（{weekday}）"


def render_handoff_draft(ticket: Ticket, now: datetime, settings: object) -> HandoffDraftResponse:
    """一次返信の下書きを生成して返す。

    LLMを使わない。ログに氏名・メール・問い合わせ内容・文面を出力しない。

    Args:
        ticket: 対象チケット。
        now: 現在時刻（tzinfo 付き）。呼び出し側から渡す。
        settings: HANDOFF_REPLY_BUSINESS_DAYS / SUPPORT_SIGNATURE を持つ設定オブジェクト。

    Returns:
        HandoffDraftResponse。
    """
    logger.info("一次返信下書きを生成します: ticket_id=%s", ticket.ticket_id)

    assigned = ticket.assigned_team if ticket.assigned_team else "担当部署"
    contact_dt = add_business_time(now, settings.HANDOFF_REPLY_BUSINESS_DAYS, settings)  # type: ignore[attr-defined]
    contact_by_date = _format_contact_date(contact_dt)

    draft_text = (
        _TEMPLATE
        .replace("{お客様名}", ticket.customer_name)
        .replace("{受付番号}", ticket.ticket_id)
        .replace("{担当}", assigned)
        .replace("{連絡予定日}", contact_by_date)
        .replace("{窓口名}", settings.SUPPORT_SIGNATURE)  # type: ignore[attr-defined]
    )

    return HandoffDraftResponse(
        ticket_id=ticket.ticket_id,
        draft_text=draft_text,
        contact_by_date=contact_by_date,
        is_handoff=ticket.handling_type == "専門部署へ引き継ぎ",
    )
