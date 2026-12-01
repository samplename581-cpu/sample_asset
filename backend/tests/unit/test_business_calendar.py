"""business_calendar.py の単体テスト。

created_at は UTC の datetime として渡す（Asia/Tokyo との変換は business_calendar.py 内で行う）。
テスト用の基準週：2025-01-06（月）〜 2025-01-10（金）
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from helpdesk.config import Settings
from helpdesk.domain.business_calendar import (
    compute_due_at,
    deadline_status,
    next_business_start,
)

JST = ZoneInfo("Asia/Tokyo")
UTC = UTC

# テスト用日付
# 2025-01-06 月曜
# 2025-01-07 火曜
# 2025-01-08 水曜
# 2025-01-09 木曜
# 2025-01-10 金曜
# 2025-01-11 土曜
# 2025-01-12 日曜
# 2025-01-13 月曜
# 2025-01-14 火曜
# 2025-01-15 水曜


def make_settings(**kwargs: object) -> Settings:
    """テスト用 Settings を生成する（デフォルトは標準営業時間・祝日なし）。"""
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
    }
    defaults.update(kwargs)
    return Settings(**defaults)  # type: ignore[arg-type]


def jst(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """JST の datetime を返す（tzinfo 付き）。"""
    return datetime(year, month, day, hour, minute, tzinfo=JST)


def utc_from_jst(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """JST 時刻を UTC datetime として返す（UTC+9 の逆変換）。"""
    return jst(year, month, day, hour, minute).astimezone(UTC)


# ---------------------------------------------------------------------------
# 計算例 6 件
# ---------------------------------------------------------------------------


def test_monday_1700_chuu_1_business_day() -> None:
    """月曜 17:00（JST）・緊急度「中」（1営業日）→ 火曜 17:00（JST）。"""
    settings = make_settings()
    created_at = utc_from_jst(2025, 1, 6, 17)  # 月曜 17:00 JST
    due = compute_due_at(created_at, "中", settings)
    assert due == jst(2025, 1, 7, 17)


def test_friday_1700_chuu_1_business_day() -> None:
    """金曜 17:00（JST）・緊急度「中」（1営業日）→ 月曜 17:00（JST）。"""
    settings = make_settings()
    created_at = utc_from_jst(2025, 1, 10, 17)  # 金曜 17:00 JST
    due = compute_due_at(created_at, "中", settings)
    assert due == jst(2025, 1, 13, 17)


def test_monday_2000_high_same_day() -> None:
    """月曜 20:00（JST）・緊急度「高」（当日中）→ 火曜 18:00（JST）。"""
    settings = make_settings()
    created_at = utc_from_jst(2025, 1, 6, 20)  # 月曜 20:00 JST（営業時間外）
    due = compute_due_at(created_at, "高", settings)
    assert due == jst(2025, 1, 7, 18)


def test_saturday_1000_high_same_day() -> None:
    """土曜 10:00（JST）・緊急度「高」（当日中）→ 月曜 18:00（JST）。"""
    settings = make_settings()
    created_at = utc_from_jst(2025, 1, 11, 10)  # 土曜 10:00 JST（休業日）
    due = compute_due_at(created_at, "高", settings)
    assert due == jst(2025, 1, 13, 18)


def test_sunday_1000_low_2_business_days() -> None:
    """日曜 10:00（JST）・緊急度「低」（2営業日）→ 火曜 18:00（JST）。"""
    settings = make_settings()
    created_at = utc_from_jst(2025, 1, 12, 10)  # 日曜 10:00 JST（休業日）
    due = compute_due_at(created_at, "低", settings)
    assert due == jst(2025, 1, 14, 18)


def test_monday_1000_none_1_business_day() -> None:
    """月曜 10:00（JST）・緊急度 None（1営業日）→ 火曜 10:00（JST）。"""
    settings = make_settings()
    created_at = utc_from_jst(2025, 1, 6, 10)  # 月曜 10:00 JST（営業時間内）
    due = compute_due_at(created_at, None, settings)
    assert due == jst(2025, 1, 7, 10)


# ---------------------------------------------------------------------------
# 祝日テスト
# ---------------------------------------------------------------------------


def test_holiday_skips_business_day() -> None:
    """HOLIDAYS に月曜日を設定すると、金曜 17:00・緊急度「中」の期限が翌週火曜 17:00 になること。"""
    # 2025-01-13（月）を祝日に設定
    settings = make_settings(HOLIDAYS="2025-01-13")
    created_at = utc_from_jst(2025, 1, 10, 17)  # 金曜 17:00 JST
    due = compute_due_at(created_at, "中", settings)
    # 月曜が祝日なので次の営業日は火曜（2025-01-14）
    assert due == jst(2025, 1, 14, 17)


def test_multiple_holidays_skipped() -> None:
    """複数祝日を HOLIDAYS に指定したとき、すべてスキップされること。"""
    # 月曜・火曜を両方祝日に
    settings = make_settings(HOLIDAYS="2025-01-13,2025-01-14")
    created_at = utc_from_jst(2025, 1, 10, 17)  # 金曜 17:00 JST
    due = compute_due_at(created_at, "中", settings)
    # 月・火が祝日なので次の営業日は水曜（2025-01-15）
    assert due == jst(2025, 1, 15, 17)


# ---------------------------------------------------------------------------
# next_business_start テスト
# ---------------------------------------------------------------------------


def test_next_business_start_in_hours_returns_same() -> None:
    """営業時間内・営業日なら dt をそのまま返すこと。"""
    settings = make_settings()
    dt = utc_from_jst(2025, 1, 6, 10)  # 月曜 10:00 JST（営業時間内）
    result = next_business_start(dt, settings)
    assert result == jst(2025, 1, 6, 10)


def test_next_business_start_before_hours() -> None:
    """営業開始前（同日）なら当日の BUSINESS_START を返すこと。"""
    settings = make_settings()
    dt = utc_from_jst(2025, 1, 6, 7)  # 月曜 07:00 JST（営業開始前）
    result = next_business_start(dt, settings)
    assert result == jst(2025, 1, 6, 9)


def test_next_business_start_after_hours() -> None:
    """終業後（同日）なら翌営業日の BUSINESS_START を返すこと。"""
    settings = make_settings()
    dt = utc_from_jst(2025, 1, 6, 20)  # 月曜 20:00 JST（終業後）
    result = next_business_start(dt, settings)
    assert result == jst(2025, 1, 7, 9)


def test_next_business_start_weekend() -> None:
    """土曜日なら次の月曜の BUSINESS_START を返すこと。"""
    settings = make_settings()
    dt = utc_from_jst(2025, 1, 11, 10)  # 土曜 10:00 JST
    result = next_business_start(dt, settings)
    assert result == jst(2025, 1, 13, 9)


# ---------------------------------------------------------------------------
# deadline_status テスト
# ---------------------------------------------------------------------------


@pytest.fixture()
def std_settings() -> Settings:
    return make_settings()


def test_deadline_status_responded(std_settings: Settings) -> None:
    """first_response_at がある場合は 'responded' を返すこと。"""
    due = jst(2025, 1, 7, 17)
    first_response = jst(2025, 1, 7, 10)
    now = jst(2025, 1, 7, 9)
    assert deadline_status(due, first_response, now, std_settings) == "responded"


def test_deadline_status_overdue(std_settings: Settings) -> None:
    """now > due_at のとき 'overdue' を返すこと。"""
    due = jst(2025, 1, 7, 17)
    now = jst(2025, 1, 7, 18)
    assert deadline_status(due, None, now, std_settings) == "overdue"


def test_deadline_status_warning(std_settings: Settings) -> None:
    """due_at まで DEADLINE_WARNING_HOURS 以内のとき 'warning' を返すこと。"""
    due = jst(2025, 1, 7, 17)
    now = jst(2025, 1, 7, 15, 30)  # 残り 1h30m（2h 以内）
    assert deadline_status(due, None, now, std_settings) == "warning"


def test_deadline_status_ok(std_settings: Settings) -> None:
    """余裕があるとき 'ok' を返すこと。"""
    due = jst(2025, 1, 7, 17)
    now = jst(2025, 1, 7, 10)  # 残り 7h
    assert deadline_status(due, None, now, std_settings) == "ok"


def test_deadline_status_exactly_at_warning_boundary(std_settings: Settings) -> None:
    """残り時間がちょうど DEADLINE_WARNING_HOURS のとき 'warning' を返すこと（境界値）。"""
    due = jst(2025, 1, 7, 17)
    now = jst(2025, 1, 7, 15)  # 残り 2h = DEADLINE_WARNING_HOURS
    assert deadline_status(due, None, now, std_settings) == "warning"


def test_deadline_status_just_over_warning_boundary(std_settings: Settings) -> None:
    """残り時間が DEADLINE_WARNING_HOURS を 1 分超えるとき 'ok' を返すこと（境界値）。"""
    due = jst(2025, 1, 7, 17)
    now = jst(2025, 1, 7, 14, 59)  # 残り 2h1m
    assert deadline_status(due, None, now, std_settings) == "ok"
