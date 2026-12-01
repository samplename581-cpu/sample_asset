"""Integration tests for POST /api/v1/tickets/{ticket_id}/first-response
and deadline fields in GET /api/v1/tickets / GET /api/v1/tickets/{ticket_id}.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """TestClient with isolated seed/runtime/index directories."""
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    index_dir = tmp_path / "index"
    index_dir.mkdir()

    tickets = [
        {
            "ticket_id": "TKT-00000001",
            "title": "テスト",
            "description": "テスト用の説明です",
            # 2025-01-06 は月曜日（平日）
            "created_at": "2025-01-06T00:00:00+00:00",
            "customer_name": "テスト 太郎",
            "category": "配送関連",
            "priority": "中",
            "status": "未対応",
            "assigned_team": None,
            "resolution": None,
            "version": 1,
        }
    ]
    (seed_dir / "tickets.json").write_text(
        json.dumps(tickets, ensure_ascii=False), encoding="utf-8"
    )
    (seed_dir / "tickets_app.json").write_text(
        json.dumps(tickets, ensure_ascii=False), encoding="utf-8"
    )
    (seed_dir / "masters.json").write_text(
        json.dumps(
            {
                "categories": [{"category_id": "CAT01", "category_name": "配送関連"}],
                "priorities": [{"priority_id": "P01", "priority_name": "高"}],
                "support-teams": [{"team_id": "T01", "team_name": "窓口担当"}],
                "statuses": [{"status_id": "ST01", "status_name": "未対応"}],
                "handling-types": [],
                "inquiry-types": [
                    {"inquiry_type_id": "IT01", "inquiry_type_name": "配送について"}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    dim = 64
    chunks = [
        {
            "chunk_id": "c1",
            "document_id": "doc1",
            "text": "テスト",
            "title": "テスト",
            "source": "test",
            "document_type": "faq",
            "category": "配送関連",
            "position": 0,
        }
    ]
    (index_dir / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    (index_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "created_at": "2025-01-01T00:00:00+09:00",
                "embedding_provider": "mock",
                "embedding_model": "mock-embedding-v1",
                "dimension": dim,
                "distance": "cosine",
                "chunk_count": 1,
                "source_hash": "sha256:test",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    v = np.zeros((1, dim), dtype=np.float32)
    v[0, 0] = 1.0
    np.save(str(index_dir / "vectors.npy"), v)

    monkeypatch.setenv("SEED_DATA_DIR", str(seed_dir))
    monkeypatch.setenv("RUNTIME_DATA_DIR", str(runtime_dir))
    monkeypatch.setenv("INDEX_DIR", str(index_dir))
    monkeypatch.setenv("EMBEDDING_DIMENSION", str(dim))

    from helpdesk.config import get_settings

    get_settings.cache_clear()
    from helpdesk.main import app  # noqa: PLC0415

    with TestClient(app) as c:
        yield c

    get_settings.cache_clear()


TICKET_ID = "TKT-00000001"


def test_list_tickets_has_due_at_and_deadline_status(client: TestClient) -> None:
    """`GET /tickets` のレスポンスに due_at と deadline_status が含まれること。"""
    res = client.get("/api/v1/tickets")
    assert res.status_code == 200
    page = res.json()
    assert "items" in page
    assert len(page["items"]) >= 1
    item = page["items"][0]
    assert "due_at" in item, "due_at がレスポンスに含まれていない"
    assert "deadline_status" in item, "deadline_status がレスポンスに含まれていない"
    assert item["deadline_status"] in ("ok", "warning", "overdue", "responded")


def test_get_ticket_has_due_at_and_deadline_status(client: TestClient) -> None:
    """`GET /tickets/{id}` のレスポンスに due_at と deadline_status が含まれること。"""
    res = client.get(f"/api/v1/tickets/{TICKET_ID}")
    assert res.status_code == 200
    data = res.json()
    assert "due_at" in data
    assert "deadline_status" in data


def test_first_response_201(client: TestClient) -> None:
    """`POST /tickets/{id}/first-response` の正常系: 201 と TicketResponse が返ること。"""
    payload = {"response_type": "一次返信"}
    res = client.post(f"/api/v1/tickets/{TICKET_ID}/first-response", json=payload)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["first_response_at"] is not None
    assert body["first_response_type"] == "一次返信"
    assert body["version"] == 2
    assert body["deadline_status"] == "responded"


def test_first_response_duplicate_409(client: TestClient) -> None:
    """二重記録時に 409 が返ること。"""
    payload = {"response_type": "一次返信"}
    client.post(f"/api/v1/tickets/{TICKET_ID}/first-response", json=payload)
    res = client.post(f"/api/v1/tickets/{TICKET_ID}/first-response", json=payload)
    assert res.status_code == 409
    assert res.headers["content-type"].startswith("application/problem+json")


def test_first_response_future_responded_at_422(client: TestClient) -> None:
    """`responded_at` が未来の場合 422 が返ること。"""
    payload = {
        "response_type": "一次返信",
        "responded_at": "2099-12-31T23:59:59+00:00",
    }
    res = client.post(f"/api/v1/tickets/{TICKET_ID}/first-response", json=payload)
    assert res.status_code == 422


def test_first_response_before_created_at_422(client: TestClient) -> None:
    """`responded_at` がチケット受付より前の場合 422 が返ること。"""
    # created_at は "2025-01-06T00:00:00+00:00"
    payload = {
        "response_type": "一次返信",
        "responded_at": "2024-01-01T00:00:00+00:00",
    }
    res = client.post(f"/api/v1/tickets/{TICKET_ID}/first-response", json=payload)
    assert res.status_code == 422
