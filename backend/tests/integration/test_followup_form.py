from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from helpdesk.domain.followup_link import append_followup_footer, make_token, verify_token

_PROJECT = Path(__file__).resolve().parents[3]
_TEMPLATE = _PROJECT / "assets" / "source" / "business_tools" / "inquiry_management.xlsx"

_BED = {
    "customer_name": "青木 千尋",
    "customer_email": "chihiro@example.com",
    "order_number": "MK-24588",
    "product_name": "ベッドフレーム「ヒノキ」",
    "inquiry_type": "商品の傷・不具合",
    "description": "昨日届いたベッドフレームの脚が1本割れていて、ぐらぐらして使えません。",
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
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://demo.test:8000/")
    monkeypatch.delenv("FOLLOWUP_LINK_SECRET", raising=False)
    for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
        monkeypatch.delenv(key, raising=False)
    from helpdesk.config import get_settings

    get_settings.cache_clear()
    from helpdesk.main import app

    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _ticket_and_link(client: TestClient) -> tuple[str, str]:
    res = client.post("/api/v1/tickets", json=_BED)
    assert res.status_code == 201, res.text
    tid = res.json()["ticket_id"]
    link = client.get(f"/api/v1/tickets/{tid}/followup-link")
    assert link.status_code == 200
    url = urlparse(link.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "http://demo.test:8000/followup.html"
    q = parse_qs(url.query)
    assert q["t"] == [tid]
    return tid, q["k"][0]


def test_customer_followup_is_attached_to_ticket(client: TestClient) -> None:
    tid, token = _ticket_and_link(client)

    info = client.get("/api/v1/public/followup", params={"t": tid, "k": token})
    assert info.status_code == 200
    assert info.json()["ticket_id"] == tid
    assert "customer_name" not in info.json()
    assert "description" not in info.json()

    sent = client.post(
        "/api/v1/public/followup",
        json={"ticket_id": tid, "token": token, "body": "写真を撮りました。脚の付け根にひびがあります。"},
    )
    assert sent.status_code == 201, sent.text

    ticket = client.get(f"/api/v1/tickets/{tid}").json()
    assert ticket["customer_messages"][-1]["body"].startswith("写真を撮りました")
    assert ticket["customer_messages"][-1]["channel"] == "追加連絡フォーム"
    assert ticket["status"] == "未対応"
    listed = client.get("/api/v1/tickets", params={"limit": 50}).json()["items"]
    assert next(t for t in listed if t["ticket_id"] == tid)["awaiting_reply_since"] is not None


def test_wrong_token_is_rejected_without_details(client: TestClient) -> None:
    tid, token = _ticket_and_link(client)
    bad = "0" * 32 if token != "0" * 32 else "1" * 32

    assert client.get("/api/v1/public/followup", params={"t": tid, "k": bad}).status_code == 404
    res = client.post("/api/v1/public/followup", json={"ticket_id": tid, "token": bad, "body": "x"})
    assert res.status_code == 404
    assert client.get(f"/api/v1/tickets/{tid}").json()["customer_messages"] == []


def test_token_for_one_ticket_does_not_open_another(client: TestClient) -> None:
    tid1, token1 = _ticket_and_link(client)
    tid2, _ = _ticket_and_link(client)
    assert client.get("/api/v1/public/followup", params={"t": tid2, "k": token1}).status_code == 404


def test_link_survives_restart(tmp_path: Path, client: TestClient) -> None:
    tid, token = _ticket_and_link(client)
    secret = (tmp_path / "runtime" / "followup_link_secret").read_text(encoding="utf-8").strip().encode()
    assert verify_token(secret, tid, token)


def test_footer_is_added_once() -> None:
    url = "http://demo.test/followup.html?t=Q1&k=abc"
    once = append_followup_footer("ご連絡ありがとうございます。", url)
    assert once.count(url) == 1
    assert append_followup_footer(once, url) == once


def test_token_depends_on_secret() -> None:
    assert make_token(b"a", "Q1020-01") != make_token(b"b", "Q1020-01")
