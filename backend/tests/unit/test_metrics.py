"""backend/src/helpdesk/api/metrics.py の単体テスト。

純粋な計算ロジック（_compute_metrics）を直接テストする。
テスト用の基準週：2025-01-06（月）〜 2025-01-10（金）
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from helpdesk.api.metrics import _compute_metrics
from helpdesk.config import Settings
from helpdesk.domain.models import Ticket

JST = ZoneInfo("Asia/Tokyo")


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


def utc_dt(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """UTC の datetime を返す。"""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def jst_dt(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """JST の datetime を UTC に変換して返す。"""
    return datetime(year, month, day, hour, minute, tzinfo=JST).astimezone(UTC)


def make_ticket(
    ticket_id: str,
    created_at: datetime,
    priority: str | None = "中",
    first_response_at: datetime | None = None,
    first_response_type: str | None = None,
) -> Ticket:
    return Ticket(
        ticket_id=ticket_id,
        title=f"テストチケット {ticket_id}",
        description="テスト用の説明文",
        created_at=created_at,
        customer_name="テスト 太郎",
        status="未対応",
        version=1,
        priority=priority,
        first_response_at=first_response_at,
        first_response_type=first_response_type,  # type: ignore[arg-type]
    )


SETTINGS = make_settings()


# ---------------------------------------------------------------------------
# TC-1: 返信済みが 0 件のとき frt_avg / frt_median / sl_rate が None
# ---------------------------------------------------------------------------


def test_no_responded_returns_none_metrics() -> None:
    """返信済みチケットが 0 件のとき frt_avg_minutes, frt_median_minutes, sl_rate は None。"""
    created = jst_dt(2025, 1, 6, 10, 0)  # 月曜 10:00 JST
    tickets = [
        make_ticket("TKT-00000001", created),
        make_ticket("TKT-00000002", created),
    ]
    # 未来の now → overdue_open = 0
    now = jst_dt(2025, 1, 6, 11, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert result.total == 2
    assert result.responded == 0
    assert result.frt_avg_minutes is None
    assert result.frt_median_minutes is None
    assert result.sl_rate is None


# ---------------------------------------------------------------------------
# TC-2: FRT 平均の計算（複数件）
# ---------------------------------------------------------------------------


def test_frt_avg_multiple_tickets() -> None:
    """複数チケットの FRT 平均が正しく計算される。"""
    created = jst_dt(2025, 1, 6, 9, 0)  # 月曜 09:00 JST
    # 60分後に返信
    resp1 = jst_dt(2025, 1, 6, 10, 0)   # +60 min
    # 120分後に返信
    resp2 = jst_dt(2025, 1, 6, 11, 0)   # +120 min
    tickets = [
        make_ticket("TKT-00000001", created, first_response_at=resp1, first_response_type="一次返信"),
        make_ticket("TKT-00000002", created, first_response_at=resp2, first_response_type="回答"),
    ]
    now = jst_dt(2025, 1, 6, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert result.responded == 2
    assert result.frt_avg_minutes == pytest.approx(90.0)


# ---------------------------------------------------------------------------
# TC-3: FRT 中央値（奇数件・偶数件）
# ---------------------------------------------------------------------------


def test_frt_median_odd_count() -> None:
    """奇数件（3件）の FRT 中央値 = ソート済みリストの中央値。"""
    created = jst_dt(2025, 1, 6, 9, 0)
    tickets = [
        make_ticket(
            f"TKT-{str(i).zfill(8)}",
            created,
            first_response_at=jst_dt(2025, 1, 6, 9, m),
            first_response_type="一次返信",
        )
        for i, m in enumerate([10, 30, 50], start=1)  # 10, 30, 50 分後
    ]
    now = jst_dt(2025, 1, 6, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    # sorted = [10, 30, 50], n=3, median = sorted[1] = 30
    assert result.frt_median_minutes == pytest.approx(30.0)


def test_frt_median_even_count() -> None:
    """偶数件（4件）の FRT 中央値 = (sorted[n//2-1] + sorted[n//2]) / 2。"""
    created = jst_dt(2025, 1, 6, 9, 0)
    tickets = [
        make_ticket(
            f"TKT-{str(i).zfill(8)}",
            created,
            first_response_at=jst_dt(2025, 1, 6, 9, m),
            first_response_type="一次返信",
        )
        for i, m in enumerate([10, 20, 30, 40], start=1)  # 10, 20, 30, 40 分後
    ]
    now = jst_dt(2025, 1, 6, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    # sorted = [10, 20, 30, 40], n=4, median = (sorted[1] + sorted[2]) / 2 = (20+30)/2 = 25
    assert result.frt_median_minutes == pytest.approx(25.0)


# ---------------------------------------------------------------------------
# TC-4: SL の計算（1 営業日以内に返信した件の割合）
# ---------------------------------------------------------------------------


def test_sl_rate_calculation() -> None:
    """1 営業日以内に返信した件の割合。

    add_business_time(月曜09:00, 1営業日=9h) = 月曜18:00。
    月曜18:00 以内に返信 → SL 達成、それ以降 → SL 超過。
    """
    created = jst_dt(2025, 1, 6, 9, 0)   # 月曜 09:00 JST

    # add_business_time(月曜09:00, 1日分=9h) = 月曜18:00 JST
    sl_ok1 = jst_dt(2025, 1, 6, 12, 0)   # 月曜 12:00: SL 内
    sl_ok2 = jst_dt(2025, 1, 6, 18, 0)   # 月曜 18:00: SL 内 (<=)
    sl_ng  = jst_dt(2025, 1, 7, 9, 0)    # 火曜 09:00: SL 超過

    tickets = [
        make_ticket("TKT-00000001", created, first_response_at=sl_ok1, first_response_type="一次返信"),
        make_ticket("TKT-00000002", created, first_response_at=sl_ok2, first_response_type="回答"),
        make_ticket("TKT-00000003", created, first_response_at=sl_ng,  first_response_type="回答"),
    ]
    now = jst_dt(2025, 1, 7, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert result.responded == 3
    # sl_ok1 (月曜12:00) ≤ 月曜18:00 → OK
    # sl_ok2 (月曜18:00) ≤ 月曜18:00 → OK
    # sl_ng  (火曜09:00) > 月曜18:00 → NG
    assert result.sl_rate == pytest.approx(2 / 3)


# ---------------------------------------------------------------------------
# TC-5: overdue_open のカウント
# ---------------------------------------------------------------------------


def test_overdue_open_count() -> None:
    """未返信かつ now > due_at の件数が overdue_open に正しく反映される。"""
    # 月曜 09:00 作成・緊急度「中」 → due_at = 火曜 09:00 (1営業日後)
    created = jst_dt(2025, 1, 6, 9, 0)
    tickets = [
        make_ticket("TKT-00000001", created, priority="中"),  # 未返信
        make_ticket("TKT-00000002", created, priority="中"),  # 未返信
        make_ticket(                                           # 返信済み → overdue 対象外
            "TKT-00000003",
            created,
            priority="中",
            first_response_at=jst_dt(2025, 1, 6, 10, 0),
            first_response_type="一次返信",
        ),
    ]
    # 火曜 10:00: due_at(火曜 09:00) を超えているので未返信 2 件が overdue
    now = jst_dt(2025, 1, 7, 10, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert result.overdue_open == 2


def test_overdue_open_zero_before_due() -> None:
    """due_at 前の now では overdue_open = 0。"""
    created = jst_dt(2025, 1, 6, 9, 0)
    tickets = [make_ticket("TKT-00000001", created, priority="中")]
    # 月曜 10:00: due_at (火曜 09:00) 未到来
    now = jst_dt(2025, 1, 6, 10, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert result.overdue_open == 0


# ---------------------------------------------------------------------------
# TC-6: by_response_type の集計
# ---------------------------------------------------------------------------


def test_by_response_type_aggregation() -> None:
    """一次返信・回答の件数と FRT 平均が正しく集計される。常に両キーが存在する。"""
    created = jst_dt(2025, 1, 6, 9, 0)

    tickets = [
        make_ticket(
            "TKT-00000001", created,
            first_response_at=jst_dt(2025, 1, 6, 9, 30),
            first_response_type="一次返信",
        ),
        make_ticket(
            "TKT-00000002", created,
            first_response_at=jst_dt(2025, 1, 6, 10, 0),
            first_response_type="一次返信",
        ),
        make_ticket(
            "TKT-00000003", created,
            first_response_at=jst_dt(2025, 1, 6, 9, 20),
            first_response_type="回答",
        ),
    ]
    now = jst_dt(2025, 1, 6, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    # 両キーが常に存在する
    assert "一次返信" in result.by_response_type
    assert "回答" in result.by_response_type

    primary = result.by_response_type["一次返信"]
    answer = result.by_response_type["回答"]

    assert primary.count == 2
    # (30 + 60) / 2 = 45 分
    assert primary.frt_avg_minutes == pytest.approx(45.0)

    assert answer.count == 1
    assert answer.frt_avg_minutes == pytest.approx(20.0)


def test_by_response_type_empty_key_has_zero_count() -> None:
    """返信件数が 0 のキーも by_response_type に含まれ、count=0 / frt_avg=None。"""
    created = jst_dt(2025, 1, 6, 9, 0)
    tickets = [
        make_ticket(
            "TKT-00000001", created,
            first_response_at=jst_dt(2025, 1, 6, 9, 30),
            first_response_type="一次返信",
        ),
    ]
    now = jst_dt(2025, 1, 6, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert "回答" in result.by_response_type
    assert result.by_response_type["回答"].count == 0
    assert result.by_response_type["回答"].frt_avg_minutes is None


def test_total_count() -> None:
    """total は返信の有無を問わず全チケット数を返す。"""
    created = jst_dt(2025, 1, 6, 9, 0)
    tickets = [
        make_ticket("TKT-00000001", created),
        make_ticket(
            "TKT-00000002", created,
            first_response_at=jst_dt(2025, 1, 6, 10, 0),
            first_response_type="回答",
        ),
        make_ticket("TKT-00000003", created),
    ]
    now = jst_dt(2025, 1, 6, 12, 0)
    result = _compute_metrics(tickets, now, SETTINGS)

    assert result.total == 3
    assert result.responded == 1
