"""一次返信の下書きテンプレート生成。LLMを使わない。

プライバシーポリシー：
  - ticket_id のみログに出す
  - 氏名・メールアドレス・問い合わせ内容・下書き文面はログに含めない
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from helpdesk.domain.business_calendar import add_business_time
from helpdesk.domain.models import HandoffDraftResponse, HandoffMemoResponse, Ticket

logger = logging.getLogger(__name__)

_WEEKDAY_NAMES = ["日", "月", "火", "水", "木", "金", "土"]
_JST = ZoneInfo("Asia/Tokyo")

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


_MEMO_TEMPLATE = """{担当}さま

お疲れさまです。窓口です。
次のお問い合わせの対応をお願いします。

■受付番号：{受付番号}（受付 {受付日時}）
■緊急度：{緊急度}　／　お客様への初回返信期限：{期限}
■お客様：{お客様名} 様
■注文番号：{注文番号}
■商品：{商品名}
■お問い合わせ内容：
{内容}
■写真：{写真}
{注文情報}■お客様への連絡状況：{連絡状況}
{備考}
対応を始めたら、管理シートのステータスを「対応中」にしてください。

窓口"""


def _fmt(dt: datetime) -> str:
    local = dt.astimezone(_JST)
    return f"{local.month}/{local.day}（{_WEEKDAY_NAMES[local.isoweekday() % 7]}）{local:%H:%M}"


def render_handoff_memo(
    ticket: Ticket,
    due_at: datetime,
    order: Mapping[str, Any] | None,
) -> HandoffMemoResponse:
    """専門部署への引き継ぎメモ（社内向け）の下書きを作る。LLM を使わない。送信しない。

    観察では、引き継ぎは「フォーム通知メールに一言添えて転送」だけで、緊急度・期限・
    お客様へ何を伝えたかが伝わっていなかった。お客様 FB「他の部署への伝達も、内部とはいえ
    一度人の目で確認できるようにしてほしい」に合わせ、下書きを画面に出して担当者が直してから送る。
    """
    logger.info("引き継ぎメモ下書きを生成します: ticket_id=%s", ticket.ticket_id)
    team = ticket.assigned_team if ticket.assigned_team and ticket.assigned_team != "窓口担当" else "担当部署"
    if ticket.first_response_at is not None:
        contact = f"{_fmt(ticket.first_response_at)} に{ticket.first_response_type or '返信'}済み"
    else:
        contact = "まだ連絡していません（窓口から一次返信を送る予定）"
    order_lines = ""
    if order:
        order_lines = (
            f"■注文管理システム：{order.get('shipping_status') or '—'}"
            f"／配送予定日 {order.get('delivery_date') or '—'}"
            f"／色 {order.get('color') or '—'}／品番 {order.get('product_code') or '—'}\n"
        )
    body = (
        _MEMO_TEMPLATE.replace("{担当}", team)
        .replace("{受付番号}", ticket.ticket_id)
        .replace("{受付日時}", _fmt(ticket.created_at))
        .replace("{緊急度}", ticket.priority or "未判定")
        .replace("{期限}", _fmt(due_at))
        .replace("{お客様名}", ticket.customer_name)
        .replace("{注文番号}", ticket.order_number or "（記入なし）")
        .replace("{商品名}", ticket.product_name or "（記入なし）")
        .replace("{内容}", ticket.description)
        .replace("{写真}", "あり（フォームに添付）" if ticket.has_attachment else "なし")
        .replace("{注文情報}", order_lines)
        .replace("{連絡状況}", contact)
        .replace("{備考}", f"■備考：{ticket.notes}\n" if ticket.notes else "")
    )
    urgent = "【至急】" if ticket.priority == "高" else ""
    subject = f"{urgent}【引き継ぎ】{ticket.ticket_id} {ticket.category or 'お問い合わせ'}"
    return HandoffMemoResponse(ticket_id=ticket.ticket_id, to_team=team, subject=subject, body=body)
