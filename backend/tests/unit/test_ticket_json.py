"""Unit tests for JsonTicketRepository."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from helpdesk.adapters.ticket_json import JsonTicketRepository
from helpdesk.domain.errors import ConflictError, NotFoundError
from helpdesk.domain.models import TicketCreate, TicketUpdate


@pytest.fixture()
def tmp_repo(tmp_path: Path) -> JsonTicketRepository:
    """Create a fresh repository backed by a temporary directory."""
    seed_dir = tmp_path / "seed"
    runtime_dir = tmp_path / "runtime"
    seed_dir.mkdir()

    # Write minimal seed tickets
    tickets = [
        {
            "ticket_id": "TKT-00000001",
            "title": "VPN接続障害",
            "description": "VPNに接続できない",
            "created_at": "2025-01-01T00:00:00+00:00",
            "customer_name": "顧客A",
            "category": "配送関連",
            "priority": "中",
            "status": "未対応",
            "assigned_team": None,
            "resolution": None,
            "version": 1,
        },
        {
            "ticket_id": "TKT-00000002",
            "title": "パスワードリセット",
            "description": "パスワードを忘れた",
            "created_at": "2025-01-02T00:00:00+00:00",
            "customer_name": "顧客B",
            "category": "組み立て・使い方",
            "priority": "低",
            "status": "完了",
            "assigned_team": "窓口担当",
            "resolution": "リセット済み",
            "version": 1,
        },
    ]
    (seed_dir / "tickets.json").write_text(
        json.dumps(tickets, ensure_ascii=False), encoding="utf-8"
    )
    return JsonTicketRepository(
        seed_data_dir=str(seed_dir),
        runtime_data_dir=str(runtime_dir),
    )


def test_seed_init(tmp_repo: JsonTicketRepository) -> None:
    """seed JSON を一時ディレクトリで初期化できること。"""
    page = tmp_repo.list_tickets()
    assert len(page.items) == 2


def test_list_cursor_pagination_no_overlap_no_gap(tmp_path: Path) -> None:
    """カーソルページネーションが重複・欠落なく機能すること。"""
    seed_dir = tmp_path / "seed"
    runtime_dir = tmp_path / "runtime"
    seed_dir.mkdir()

    # 5 tickets
    tickets = [
        {
            "ticket_id": f"TKT-{i:08d}",
            "title": f"Ticket {i}",
            "description": "desc",
            "created_at": f"2025-01-0{i}T00:00:00+00:00",
            "customer_name": "顧客",
            "category": None,
            "priority": None,
            "status": "新規",
            "assigned_team": None,
            "resolution": None,
            "version": 1,
        }
        for i in range(1, 6)
    ]
    (seed_dir / "tickets.json").write_text(
        json.dumps(tickets, ensure_ascii=False), encoding="utf-8"
    )
    repo = JsonTicketRepository(
        seed_data_dir=str(seed_dir),
        runtime_data_dir=str(runtime_dir),
    )

    # 2 items per page
    collected: list[str] = []
    cursor = None
    while True:
        page = repo.list_tickets(limit=2, cursor=cursor)
        collected.extend(t.ticket_id for t in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert len(collected) == 5, "重複または欠落がある"
    assert len(set(collected)) == 5, "重複チケットが存在する"


def test_list_status_filter(tmp_repo: JsonTicketRepository) -> None:
    """status フィルタが機能すること。"""
    page_new = tmp_repo.list_tickets(status="未対応")
    assert len(page_new.items) == 1
    assert all(t.status == "未対応" for t in page_new.items)

    page_done = tmp_repo.list_tickets(status="完了")
    assert all(t.status == "完了" for t in page_done.items)


def test_create_ticket_id_prefix(tmp_repo: JsonTicketRepository) -> None:
    """`create_ticket` で `ticket_id` が管理シートと同じ「Q+受付月日-連番」であること。"""
    new_ticket = TicketCreate(
        customer_name="新規 顧客",
        customer_email="new@example.com",
        inquiry_type="配送について",
        description="説明文です",
    )
    created = tmp_repo.create_ticket(new_ticket)
    assert re.fullmatch(r"Q[0-9]{4}-[0-9]{2}", created.ticket_id)
    assert created.status == "未対応"
    assert created.created_at.tzinfo is not None


def test_create_ticket_ids_are_sequential_and_unique(tmp_repo: JsonTicketRepository) -> None:
    """受付番号はBackendが排他的に採番し、重複しないこと。"""
    ids = [
        tmp_repo.create_ticket(
            TicketCreate(
                customer_name=f"顧客{i}",
                customer_email="a@example.com",
                inquiry_type="その他",
                description="問い合わせ",
            )
        ).ticket_id
        for i in range(5)
    ]
    assert len(set(ids)) == 5
    assert ids == sorted(ids)


def test_seed_file_name_is_configurable(tmp_path: Path) -> None:
    """seed_file_nameで初期表示用Ticketを選択できること。"""
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    base = {
        "title": "t",
        "description": "d",
        "created_at": "2025-01-01T00:00:00+00:00",
        "customer_name": "顧客",
        "status": "未対応",
    }
    (seed_dir / "tickets.json").write_text(
        json.dumps([{**base, "ticket_id": "TKT-SOURCE1", "category": "配送関連"}]), encoding="utf-8"
    )
    (seed_dir / "tickets_app.json").write_text(
        json.dumps([{**base, "ticket_id": "TKT-APP0001"}]), encoding="utf-8"
    )
    repo = JsonTicketRepository(
        seed_data_dir=str(seed_dir),
        runtime_data_dir=str(tmp_path / "runtime"),
        seed_file_name="tickets_app.json",
    )
    page = repo.list_tickets()
    assert [t.ticket_id for t in page.items] == ["TKT-APP0001"]
    assert page.items[0].category is None


def test_update_ticket_version_conflict(tmp_repo: JsonTicketRepository) -> None:
    """`update_ticket` で version 不一致が `ConflictError` になること。"""
    update = TicketUpdate(version=99, status="対応中")
    with pytest.raises(ConflictError):
        tmp_repo.update_ticket("TKT-00000001", update)


def test_update_ticket_version_incremented(tmp_repo: JsonTicketRepository) -> None:
    """`update_ticket` で version がインクリメントされること。"""
    update = TicketUpdate(version=1, status="対応中")
    updated = tmp_repo.update_ticket("TKT-00000001", update)
    assert updated.version == 2


def test_atomic_file_save(tmp_repo: JsonTicketRepository, tmp_path: Path) -> None:
    """atomic ファイル保存（一時ファイル経由）が機能すること。"""
    runtime_dir = tmp_path / "runtime"
    runtime_file = runtime_dir / "tickets.json"

    # Update to trigger a save
    tmp_repo.update_ticket("TKT-00000001", TicketUpdate(version=1, status="対応中"))

    # Verify file exists and is valid JSON
    assert runtime_file.exists()
    content = runtime_file.read_text(encoding="utf-8")
    loaded = json.loads(content)
    assert isinstance(loaded, list)

    # Verify no temp files remain
    temp_files = [f for f in runtime_dir.iterdir() if f.name != "tickets.json"]
    assert len(temp_files) == 0, "一時ファイルが残っている"


# ---------------------------------------------------------------------------
# record_first_response のテスト
# ---------------------------------------------------------------------------


def test_record_first_response_success(tmp_repo: JsonTicketRepository) -> None:
    """正常系: first_response_at が保存され version が増えること。"""
    responded_at = datetime(2025, 1, 1, 10, 0, 0, tzinfo=UTC)
    updated = tmp_repo.record_first_response(
        ticket_id="TKT-00000001",
        response_type="一次返信",
        responded_at=responded_at,
    )
    assert updated.first_response_at == responded_at
    assert updated.first_response_type == "一次返信"
    assert updated.version == 2

    # メモリ上でも永続化されていること
    fetched = tmp_repo.get_ticket("TKT-00000001")
    assert fetched.first_response_at == responded_at


def test_record_first_response_conflict(tmp_repo: JsonTicketRepository) -> None:
    """二重記録時に ConflictError が送出されること。"""
    responded_at = datetime(2025, 1, 1, 10, 0, 0, tzinfo=UTC)
    tmp_repo.record_first_response(
        ticket_id="TKT-00000001",
        response_type="一次返信",
        responded_at=responded_at,
    )
    with pytest.raises(ConflictError):
        tmp_repo.record_first_response(
            ticket_id="TKT-00000001",
            response_type="回答",
            responded_at=responded_at + timedelta(hours=1),
        )


def test_record_first_response_not_found(tmp_repo: JsonTicketRepository) -> None:
    """存在しない ticket_id に NotFoundError が送出されること。"""
    with pytest.raises(NotFoundError):
        tmp_repo.record_first_response(
            ticket_id="TKT-99999999",
            response_type="一次返信",
            responded_at=datetime(2025, 1, 1, 10, 0, 0, tzinfo=UTC),
        )


def test_backward_compat_no_first_response_fields(tmp_path: Path) -> None:
    """first_response_at を持たない古い JSON でも Ticket が生成できること（後方互換）。"""
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    old_tickets = [
        {
            "ticket_id": "TKT-00000001",
            "title": "古いチケット",
            "description": "古い形式",
            "created_at": "2024-06-01T09:00:00+00:00",
            "customer_name": "旧顧客",
            "status": "未対応",
            "version": 1,
            # first_response_at / first_response_type が存在しない
        }
    ]
    (seed_dir / "tickets.json").write_text(
        json.dumps(old_tickets, ensure_ascii=False), encoding="utf-8"
    )
    repo = JsonTicketRepository(
        seed_data_dir=str(seed_dir),
        runtime_data_dir=str(tmp_path / "runtime"),
    )
    ticket = repo.get_ticket("TKT-00000001")
    assert ticket.first_response_at is None
    assert ticket.first_response_type is None
