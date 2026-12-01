"""営業時間にもとづく期限計算の純粋関数群。

datetime.now() を内部で呼ばない。now は必ず呼び出し側から渡す。
created_at は UTC 保存なので JST への変換はここで行う。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

# 緊急度 → 目安営業日数のマッピング
# "高" は特別扱い（当日中 = 次の営業開始日の終業時刻）
PRIORITY_BUSINESS_DAYS: dict[str | None, int] = {
    "高": 0,   # 当日中（終業時刻を使う特別ケース）
    "中": 1,
    "低": 2,
    None: 1,   # 未判定 = 1営業日以内
}


def _parse_hhmm(hhmm: str) -> time:
    """'HH:MM' 文字列を time オブジェクトに変換する。"""
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def _holiday_set(holidays_str: str) -> set[date]:
    """カンマ区切り YYYY-MM-DD 文字列を date の集合に変換する。空文字列は空集合を返す。"""
    if not holidays_str.strip():
        return set()
    return {date.fromisoformat(d.strip()) for d in holidays_str.split(",") if d.strip()}


def _is_business_day(d: date, holiday_set: set[date]) -> bool:
    """土日・祝日でなければ True を返す。"""
    return d.weekday() < 5 and d not in holiday_set  # 0=月 … 4=金


def _is_in_business_hours(dt: datetime, start: time, end: time) -> bool:
    """dt.time() が [start, end) の範囲内かどうかを返す。"""
    return start <= dt.time() < end


def next_business_start(dt: datetime, settings: object) -> datetime:
    """dt が営業時間内かつ営業日なら dt をそのまま返す。それ以外は次の営業開始時刻を返す。

    Args:
        dt: tzinfo 付き datetime（UTC でも JST でも可）。
        settings: BUSINESS_START / BUSINESS_END / BUSINESS_TIMEZONE / HOLIDAYS を持つ設定オブジェクト。

    Returns:
        tzinfo 付き datetime（JST）。
    """
    tz = ZoneInfo(settings.BUSINESS_TIMEZONE)  # type: ignore[attr-defined]
    start = _parse_hhmm(settings.BUSINESS_START)  # type: ignore[attr-defined]
    end = _parse_hhmm(settings.BUSINESS_END)  # type: ignore[attr-defined]
    holidays = _holiday_set(settings.HOLIDAYS)  # type: ignore[attr-defined]

    local = dt.astimezone(tz)

    if _is_business_day(local.date(), holidays) and _is_in_business_hours(local, start, end):
        return local

    # 同日の営業開始前（time < start）かつ営業日なら当日の BUSINESS_START を返す
    if local.time() < start and _is_business_day(local.date(), holidays):
        return datetime(local.year, local.month, local.day, start.hour, start.minute, tzinfo=tz)

    # 終業後または休業日 → 翌日以降の最初の営業日の BUSINESS_START を返す
    candidate = local.date() + timedelta(days=1)
    while not _is_business_day(candidate, holidays):
        candidate += timedelta(days=1)

    return datetime(candidate.year, candidate.month, candidate.day, start.hour, start.minute, tzinfo=tz)


def add_business_time(start: datetime, business_days: int, settings: object) -> datetime:
    """start から営業時間分（BUSINESS_END - BUSINESS_START）× business_days 分だけ進める。

    休業日と営業時間外はカウントしない。
    例：月曜 17:00 + 1営業日（9h）→ 火曜 17:00

    Args:
        start: tzinfo 付き datetime。営業時間内・営業日の基準点であることを前提とする。
        business_days: 追加する営業日数。
        settings: 設定オブジェクト。

    Returns:
        tzinfo 付き datetime（JST）。
    """
    tz = ZoneInfo(settings.BUSINESS_TIMEZONE)  # type: ignore[attr-defined]
    biz_start = _parse_hhmm(settings.BUSINESS_START)  # type: ignore[attr-defined]
    biz_end = _parse_hhmm(settings.BUSINESS_END)  # type: ignore[attr-defined]
    holidays = _holiday_set(settings.HOLIDAYS)  # type: ignore[attr-defined]

    day_seconds = (
        datetime.combine(date.min, biz_end) - datetime.combine(date.min, biz_start)
    ).total_seconds()
    remaining = day_seconds * business_days  # 進める秒数

    # 営業時間外（夜間・早朝・休業日）に始まる場合は、次の営業開始から数える。
    # 例: 06:40 受付を 06:40 から数えると、営業時間外の 2 時間 20 分まで
    # 「営業時間」として数えてしまい、SL 判定や連絡予定日がずれる。
    current = next_business_start(start, settings)

    while remaining > 0:
        # 今日の残り営業時間（秒）
        end_today = datetime(
            current.year, current.month, current.day, biz_end.hour, biz_end.minute, tzinfo=tz
        )
        available_today = max(0.0, (end_today - current).total_seconds())

        if remaining <= available_today:
            current = current + timedelta(seconds=remaining)
            remaining = 0
        else:
            remaining -= available_today
            # 翌営業日の開始へ
            next_day = current.date() + timedelta(days=1)
            while not _is_business_day(next_day, holidays):
                next_day += timedelta(days=1)
            current = datetime(
                next_day.year, next_day.month, next_day.day,
                biz_start.hour, biz_start.minute, tzinfo=tz,
            )

    return current


def compute_due_at(created_at: datetime, priority: str | None, settings: object) -> datetime:
    """受付日時と緊急度から初回返信の期限を計算する。

    - priority == "高"：next_business_start(created_at) が含まれる営業日の終業時刻
    - それ以外：add_business_time(next_business_start(created_at), business_days, settings)

    Args:
        created_at: UTC の datetime（tzinfo 付き）。
        priority: "高" / "中" / "低" / None。
        settings: 設定オブジェクト。

    Returns:
        tzinfo 付き datetime（JST）。
    """
    tz = ZoneInfo(settings.BUSINESS_TIMEZONE)  # type: ignore[attr-defined]
    biz_end = _parse_hhmm(settings.BUSINESS_END)  # type: ignore[attr-defined]

    base = next_business_start(created_at, settings)

    if priority == "高":
        # 当日中 = base が含まれる日の終業時刻
        return datetime(base.year, base.month, base.day, biz_end.hour, biz_end.minute, tzinfo=tz)

    business_days = PRIORITY_BUSINESS_DAYS.get(priority, 1)
    return add_business_time(base, business_days, settings)


def deadline_status(
    due_at: datetime,
    first_response_at: datetime | None,
    now: datetime,
    settings: object,
) -> str:
    """期限状態を返す。

    - first_response_at is not None → "responded"
    - now > due_at → "overdue"
    - (due_at - now) <= DEADLINE_WARNING_HOURS → "warning"
    - それ以外 → "ok"

    Args:
        due_at: 期限（tzinfo 付き datetime）。
        first_response_at: 初回返信日時。None なら未返信。
        now: 現在時刻（tzinfo 付き datetime）。
        settings: DEADLINE_WARNING_HOURS を持つ設定オブジェクト。

    Returns:
        "responded" / "overdue" / "warning" / "ok" のいずれか。
    """
    if first_response_at is not None:
        return "responded"
    if now > due_at:
        return "overdue"
    warning_hours: int = settings.DEADLINE_WARNING_HOURS  # type: ignore[attr-defined]
    if (due_at - now) <= timedelta(hours=warning_hours):
        return "warning"
    return "ok"
