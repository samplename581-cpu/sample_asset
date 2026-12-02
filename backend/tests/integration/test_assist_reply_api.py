from __future__ import annotations

import io
import json
import logging
import shutil
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

_PROJECT = Path(__file__).resolve().parents[3]
_TEMPLATE = _PROJECT / "assets" / "source" / "business_tools" / "inquiry_management.xlsx"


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
        c.tmp_path = tmp_path  # type: ignore[attr-defined]
        yield c
    get_settings.cache_clear()


_BED = {
    "customer_name": "青木 千尋",
    "customer_email": "chihiro@example.com",
    "order_number": "MK-24588",
    "product_name": "ベッドフレーム「ヒノキ」",
    "inquiry_type": "商品の傷・不具合",
    "description": "昨日届いたベッドフレームの脚が1本割れていて、ぐらぐらして使えません。小さい子どもがいるので心配です。",
    "has_attachment": True,
}


def _create(client: TestClient, payload: dict[str, object] | None = None) -> dict[str, object]:
    res = client.post("/api/v1/tickets", json=payload or _BED)
    assert res.status_code == 201, res.text
    return res.json()  # type: ignore[no-any-return]


def _sheet_rows(path: Path) -> dict[str, dict[str, object]]:
    ws = openpyxl.load_workbook(path).worksheets[0]
    header_row = next(c.row for row in ws.iter_rows(max_row=10) for c in row if c.value == "受付番号")
    headers = {c.column: c.value for c in ws[header_row] if c.value}
    out: dict[str, dict[str, object]] = {}
    for row in ws.iter_rows(min_row=header_row + 1):
        values = {headers[c.column]: c.value for c in row if c.column in headers}
        if values.get("受付番号"):
            out[str(values["受付番号"])] = values
    return out


def test_assist_returns_suggestion_order_and_faq(client: TestClient) -> None:
    t = _create(client)
    res = client.get(f"/api/v1/tickets/{t['ticket_id']}/assist")
    assert res.status_code == 200
    a = res.json()
    assert a["needs_human_confirmation"] is True
    assert a["suggestion"]["category"]["value"] == "商品不良・破損"
    assert a["suggestion"]["priority"]["value"] == "高"
    assert a["order"]["order_number"] == "MK-24588"
    assert a["faq_candidates"][0]["faq_id"] == "FAQ-06"
    assert client.get(f"/api/v1/tickets/{t['ticket_id']}").json()["category"] is None


def test_patch_updates_excel_row_and_deadline(client: TestClient) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    res = client.patch(
        f"/api/v1/tickets/{tid}",
        json={"version": 1, "category": "商品不良・破損", "priority": "高", "status": "対応中",
              "assigned_team": "修理・アフターサービス担当", "notes": "写真あり。使用できない"},
    )  # fmt: skip
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["version"] == 2 and "due_at" in body
    row = _sheet_rows(client.tmp_path / "runtime" / "sheet.xlsx")[tid]  # type: ignore[attr-defined]
    assert row["カテゴリ"] == "商品不良・破損"
    assert row["緊急度"] == "高"
    assert row["ステータス"] == "対応中"
    assert row["備考"] == "写真あり。使用できない"
    assert row["初回返信期限"]
    assert client.patch(f"/api/v1/tickets/{tid}", json={"version": 1, "status": "完了"}).status_code == 409


def test_reply_records_first_response_automatically(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    with caplog.at_level(logging.INFO):
        res = client.post(
            f"/api/v1/tickets/{tid}/reply",
            json={"body": "青木 千尋 様\nご不便をおかけし申し訳ございません。", "response_type": "一次返信",
                  "draft_source": "一次返信ひな形", "edited": True},
        )  # fmt: skip
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["delivery"] == "outbox"
    assert data["first_response_recorded"] is True
    ticket = data["ticket"]
    assert ticket["deadline_status"] == "responded"
    assert ticket["first_response_type"] == "一次返信"
    assert ticket["responses"][0]["edited"] is True
    res2 = client.post(f"/api/v1/tickets/{tid}/reply", json={"body": "回答です", "response_type": "回答"})
    assert res2.json()["first_response_recorded"] is False
    assert res2.json()["ticket"]["first_response_at"] == ticket["first_response_at"]
    row = _sheet_rows(client.tmp_path / "runtime" / "sheet.xlsx")[tid]  # type: ignore[attr-defined]
    assert "一次返信" in str(row["初回返信日時"])
    m = client.get("/api/v1/metrics/response-time").json()
    assert m["replies_from_app"] == 2
    assert m["draft_edited_rate"] == 1.0
    for r in caplog.records:
        msg = r.getMessage()
        assert "青木" not in msg and "chihiro@example.com" not in msg and "申し訳" not in msg


def test_handoff_memo_is_a_draft_with_order_info(client: TestClient) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    client.patch(f"/api/v1/tickets/{tid}", json={"version": 1, "priority": "高", "assigned_team": "修理・アフターサービス担当"})
    memo = client.get(f"/api/v1/tickets/{tid}/handoff-memo").json()
    assert memo["to_team"] == "修理・アフターサービス担当"
    assert memo["subject"].startswith("【至急】")
    assert "配達完了" in memo["body"] and "BD-HINOKI-D-NA" in memo["body"]
    assert "まだ連絡していません" in memo["body"]


def test_sheet_download_contains_all_tickets(client: TestClient) -> None:
    a = _create(client)
    b = _create(client, {**_BED, "description": "説明書をなくしました", "inquiry_type": "組み立て・使い方"})
    res = client.get("/api/v1/sheet/download")
    assert res.status_code == 200
    assert "attachment" in res.headers["content-disposition"]
    ws = openpyxl.load_workbook(io.BytesIO(res.content)).worksheets[0]
    ids = {c.value for row in ws.iter_rows() for c in row}
    assert a["ticket_id"] in ids and b["ticket_id"] in ids


def test_sheet_rebuild_recovers_output(client: TestClient) -> None:
    t = _create(client)
    out = client.tmp_path / "runtime" / "sheet.xlsx"  # type: ignore[attr-defined]
    out.unlink()
    res = client.post("/api/v1/sheet/rebuild")
    assert res.status_code == 200 and res.json()["rows"] == 1
    assert str(t["ticket_id"]) in _sheet_rows(out)


def test_ticket_ids_follow_management_sheet_format(client: TestClient) -> None:
    ids = [str(_create(client)["ticket_id"]) for _ in range(3)]
    prefix = ids[0][:6]
    assert ids == [f"{prefix}{n:02d}" for n in (1, 2, 3)]
    assert json.loads(json.dumps(ids))


def test_internal_message_is_recorded_and_reflected(client: TestClient) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    res = client.post(
        f"/api/v1/tickets/{tid}/internal-message",
        json={"to_team": "修理・アフターサービス担当", "subject": "【引き継ぎ】", "body": "対応をお願いします"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["delivery"] == "outbox"
    ticket = data["ticket"]
    assert ticket["status"] == "対応中"
    assert ticket["internal_messages"][0]["to_team"] == "修理・アフターサービス担当"
    assert ticket["first_response_at"] is None
    row = _sheet_rows(client.tmp_path / "runtime" / "sheet.xlsx")[tid]  # type: ignore[attr-defined]
    assert "修理・アフターサービス担当" in str(row["専門部署へ連絡"])


def test_list_has_priority_candidate_until_judged(client: TestClient) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    item = next(i for i in client.get("/api/v1/tickets").json()["items"] if i["ticket_id"] == tid)
    assert item["suggested_priority"] == "高"
    assert item["priority"] is None
    client.patch(f"/api/v1/tickets/{tid}", json={"version": 1, "priority": "中"})
    item = next(i for i in client.get("/api/v1/tickets").json()["items"] if i["ticket_id"] == tid)
    assert item["suggested_priority"] is None


def test_drafts_accept_unsaved_judgement(client: TestClient) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    q = "priority=%E9%AB%98&team=%E4%BF%AE%E7%90%86%E3%83%BB%E3%82%A2%E3%83%95%E3%82%BF%E3%83%BC%E3%82%B5%E3%83%BC%E3%83%93%E3%82%B9%E6%8B%85%E5%BD%93"
    memo = client.get(f"/api/v1/tickets/{tid}/handoff-memo?{q}").json()
    assert memo["to_team"] == "修理・アフターサービス担当"
    assert memo["subject"].startswith("【至急】")
    assert client.get(f"/api/v1/tickets/{tid}").json()["priority"] is None


def test_sheet_status_reports_pending(client: TestClient) -> None:
    _create(client)
    res = client.get("/api/v1/sheet/status")
    assert res.status_code == 200
    assert res.json()["pending"] == 0


def test_customer_followup_reopens_and_restarts_deadline(client: TestClient) -> None:
    t = _create(client)
    tid = str(t["ticket_id"])
    client.post(f"/api/v1/tickets/{tid}/reply", json={"body": "回答です", "response_type": "回答"})
    first = client.get(f"/api/v1/tickets/{tid}").json()
    assert first["deadline_status"] == "responded"
    assert first["awaiting_reply_since"] is None

    res = client.post(f"/api/v1/tickets/{tid}/customer-message", json={"body": "写真を送ります。まだ直っていません。"})
    assert res.status_code == 201, res.text
    after = res.json()
    assert after["status"] == "未対応"
    assert after["awaiting_reply_since"] is not None
    assert after["deadline_status"] in ("ok", "warning")
    assert after["customer_messages"][0]["body"].startswith("写真を送ります")
    assert after["first_response_at"] == first["first_response_at"]

    again = client.post(f"/api/v1/tickets/{tid}/reply", json={"body": "確認しました", "response_type": "回答"}).json()
    assert again["first_response_recorded"] is False
    assert again["ticket"]["awaiting_reply_since"] is None
    assert again["ticket"]["deadline_status"] == "responded"


def test_customer_followup_rejects_future_time(client: TestClient) -> None:
    t = _create(client)
    res = client.post(
        f"/api/v1/tickets/{t['ticket_id']}/customer-message",
        json={"body": "x", "received_at": "2099-01-01T00:00:00Z"},
    )
    assert res.status_code == 422
