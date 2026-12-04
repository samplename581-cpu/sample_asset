from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_PROJECT = Path(__file__).resolve().parents[3]
_TEMPLATE = _PROJECT / "assets" / "source" / "business_tools" / "inquiry_management.xlsx"

_SOFA = {
    "customer_name": "山田 花子",
    "customer_email": "hanako@example.com",
    "order_number": "MK-24581",
    "product_name": "3人掛けソファ「モリ」",
    "inquiry_type": "配送について",
    "description": "配送日を来週の土曜日に変更したいです。",
    "has_attachment": False,
}


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    seed = tmp_path / "seed"
    shutil.copytree(_PROJECT / "data" / "seed", seed)
    (seed / "tickets_app.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("SEED_DATA_DIR", str(seed))
    monkeypatch.setenv("RUNTIME_DATA_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("SHEET_TEMPLATE_PATH", str(_TEMPLATE))
    monkeypatch.setenv("SHEET_OUTPUT_PATH", str(tmp_path / "runtime" / "sheet.xlsx"))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "index"))
    monkeypatch.setenv("VECTOR_STORE_PROVIDER", "numpy")
    for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
        monkeypatch.delenv(key, raising=False)
    from helpdesk.config import get_settings

    get_settings.cache_clear()
    from helpdesk.main import app

    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def test_rows_reflect_the_excel_file(client: TestClient) -> None:
    before = client.get("/api/v1/sheet/rows")
    assert before.status_code == 200
    count_before = len(before.json()["rows"])

    res = client.post("/api/v1/tickets", json=_SOFA)
    assert res.status_code == 201, res.text
    tid = res.json()["ticket_id"]

    data = client.get("/api/v1/sheet/rows").json()
    headers = data["headers"]
    assert "受付番号" in headers
    assert len(data["rows"]) == count_before + 1
    last = data["rows"][-1]
    assert len(last) == len(headers)
    assert last[headers.index("受付番号")] == tid
    assert last[headers.index("お客様名")] == "山田 花子"
    assert data["pending_ids"] == []
    assert data["output_path"].endswith("sheet.xlsx")
