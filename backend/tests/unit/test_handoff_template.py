"""render_handoff_draft の単体テスト。

テスト用基準週: 2025-01-06（月）〜 2025-01-10（金）
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from helpdesk.config import Settings
from helpdesk.domain.handoff_template import render_handoff_draft
from helpdesk.domain.models import Ticket

JST = ZoneInfo("Asia/Tokyo")


def make_settings(**kwargs: object) -> Settings:
    """テスト用 Settings（標準営業時間・祝日なし）。"""
    defaults: dict[str, object] = {
        "_env_file": None,
        "LLM_PROVIDER": "mock",
        "WATSONX_API_KEY": None,
        "WATSONX_PROJECT_ID": None,
        "WATSONX_MODEL_ID": None,
        "BUSINESS_START": "09:00",
        "BUSINESS_END": "18:00",
        "BUSINESS_TIMEZONE": "Asia/Tokyo",
        "HOLIDAYS": "",
        "DEADLINE_WARNING_HOURS": 2,
        "HANDOFF_REPLY_BUSINESS_DAYS": 2,
        "SUPPORT_SIGNATURE": "お客様窓口",
    }
    defaults.update(kwargs)
    return Settings(**defaults)  # type: ignore[arg-type]


def jst(year: int, month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=JST)


def make_ticket(**kwargs: object) -> Ticket:
    defaults: dict[str, object] = {
        "ticket_id": "TKT-001",
        "title": "テスト件名",
        "description": "テスト内容",
        "created_at": jst(2025, 1, 6, 10),
        "customer_name": "田中 太郎",
        "status": "対応中",
        "handling_type": "専門部署へ引き継ぎ",
        "assigned_team": "技術サポート部",
    }
    defaults.update(kwargs)
    return Ticket(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# テスト 1: 正常系（全フィールドあり）
# ---------------------------------------------------------------------------

def test_render_handoff_draft_full_fields() -> None:
    """差し込み後の文面に必要なフィールドが全て含まれること。"""
    settings = make_settings()
    ticket = make_ticket()
    now = jst(2025, 1, 6, 10)  # 月曜 10:00 JST
    result = render_handoff_draft(ticket, now, settings)

    assert result.ticket_id == "TKT-001"
    assert "田中 太郎" in result.draft_text
    assert "TKT-001" in result.draft_text
    assert "技術サポート部" in result.draft_text
    assert result.contact_by_date in result.draft_text
    assert "お客様窓口" in result.draft_text


# ---------------------------------------------------------------------------
# テスト 2: assigned_team が None のとき「担当部署」になること
# ---------------------------------------------------------------------------

def test_render_handoff_draft_assigned_team_none() -> None:
    """assigned_team が None のとき文面の担当欄が '担当部署' になること。"""
    settings = make_settings()
    ticket = make_ticket(assigned_team=None)
    now = jst(2025, 1, 6, 10)
    result = render_handoff_draft(ticket, now, settings)

    assert "担当部署" in result.draft_text
    assert "None" not in result.draft_text


# ---------------------------------------------------------------------------
# テスト 3: assigned_team が空文字のとき「担当部署」になること
# ---------------------------------------------------------------------------

def test_render_handoff_draft_assigned_team_empty() -> None:
    """assigned_team が空文字のとき文面の担当欄が '担当部署' になること。"""
    settings = make_settings()
    ticket = make_ticket(assigned_team="")
    now = jst(2025, 1, 6, 10)
    result = render_handoff_draft(ticket, now, settings)

    assert "担当部署" in result.draft_text


# ---------------------------------------------------------------------------
# テスト 4: 連絡予定日の計算（平日月曜 10:00 から 2 営業日後 = 水曜）
# ---------------------------------------------------------------------------

def test_contact_date_weekday_monday() -> None:
    """月曜 10:00 から 2 営業日後は水曜になること。"""
    settings = make_settings()
    ticket = make_ticket()
    now = jst(2025, 1, 6, 10)  # 2025-01-06 月曜 10:00
    result = render_handoff_draft(ticket, now, settings)

    assert "1月8日（水）" == result.contact_by_date


# ---------------------------------------------------------------------------
# テスト 5: 連絡予定日の計算（金曜受付から 2 営業日後 = 翌週火曜）
# ---------------------------------------------------------------------------

def test_contact_date_friday_to_next_tuesday() -> None:
    """金曜 10:00 から 2 営業日後は翌週火曜になること。"""
    settings = make_settings()
    ticket = make_ticket()
    now = jst(2025, 1, 10, 10)  # 2025-01-10 金曜 10:00
    result = render_handoff_draft(ticket, now, settings)

    assert "1月14日（火）" == result.contact_by_date


# ---------------------------------------------------------------------------
# テスト 6: is_handoff フラグ
# ---------------------------------------------------------------------------

def test_is_handoff_true_when_handling_type_matches() -> None:
    """handling_type == '専門部署へ引き継ぎ' なら is_handoff が True になること。"""
    settings = make_settings()
    ticket = make_ticket(handling_type="専門部署へ引き継ぎ")
    now = jst(2025, 1, 6, 10)
    result = render_handoff_draft(ticket, now, settings)

    assert result.is_handoff is True


def test_is_handoff_false_when_handling_type_does_not_match() -> None:
    """handling_type が '専門部署へ引き継ぎ' 以外なら is_handoff が False になること。"""
    settings = make_settings()
    ticket = make_ticket(handling_type="FAQで回答")
    now = jst(2025, 1, 6, 10)
    result = render_handoff_draft(ticket, now, settings)

    assert result.is_handoff is False
