from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from helpdesk.adapters import sheet_tickets
from helpdesk.adapters.sheet_tickets import rows_to_tickets
from helpdesk.adapters.ticket_json import JsonTicketRepository
from helpdesk.config import Settings


def _row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "受付番号": "Q1124-01",
        "受付日時": "2026-11-24T05:05:00.000Z",
        "お客様名": "秘密 花子",
        "メールアドレス": "hanako@example.com",
        "注文番号": "MK-24631",
        "商品名": "デスク「ブナ」",
        "問い合わせ内容（要約）": "先日届いたデスクですが、\n注文した色と違うように思います。",
        "カテゴリ": "",
        "ステータス": "未対応",
        "添付画像": "desk.jpg",
        "メールID": "abc",
    }
    row.update(over)
    return row


def test_row_is_mapped_to_ticket() -> None:
    tickets, skipped = rows_to_tickets([_row()])
    assert skipped == 0
    t = tickets[0]
    assert t.ticket_id == "Q1124-01"
    assert t.created_at.isoformat() == "2026-11-24T05:05:00+00:00"
    assert t.description.startswith("先日届いたデスク")
    assert t.title.startswith("デスク「ブナ」: ")
    assert t.order_number == "MK-24631"
    assert t.has_attachment is True
    assert t.category is None


def test_drive_file_ids_extracted_and_untrusted_urls_dropped() -> None:
    fid = "1AbCdEfGhIjKlMnOpQrStUv"
    urls = [
        f"https://drive.google.com/file/d/{fid}/view?usp=drivesdk",
        f"https://drive.google.com/open?id={fid}",  # 重複は1つに
        "https://evil.example.com/file/d/1ZzZzZzZzZzZzZz/view",
        "http://drive.google.com/file/d/1YyYyYyYyYyYyYy/view",
        "javascript:alert(1)",
    ]
    tickets, _ = rows_to_tickets([_row(添付画像URL=urls)])
    assert tickets[0].attachment_file_ids == [fid]
    tickets, _ = rows_to_tickets([_row(添付画像URL="not-a-list")])
    assert tickets[0].attachment_file_ids == []


def test_empty_cells_become_none_and_no_photo() -> None:
    tickets, _ = rows_to_tickets([_row(注文番号="", 商品名="", 添付画像="", ステータス="")])
    t = tickets[0]
    assert (t.order_number, t.product_name, t.has_attachment, t.status) == (
        None, None, False, "未対応",
    )  # fmt: skip


def test_invalid_rows_are_skipped_without_logging_values(caplog: pytest.LogCaptureFixture) -> None:
    rows = [_row(), _row(受付番号="Q1124-02", メールアドレス="bad"), {"受付番号": ""}, "x"]
    with caplog.at_level(logging.WARNING):
        tickets, skipped = rows_to_tickets(rows)
    assert [t.ticket_id for t in tickets] == ["Q1124-01"]
    assert skipped == 1
    assert "row 3" in caplog.text
    assert "bad" not in caplog.text and "秘密" not in caplog.text


def test_sync_adds_new_and_keeps_body(tmp_seed_dir: Path, tmp_runtime_dir: Path) -> None:
    repo = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    tickets, _ = rows_to_tickets([_row()])
    assert repo.sync_from_sheet(tickets) == (1, 0)
    assert repo.sync_from_sheet(tickets) == (0, 0)  # 変化なしなら保存もしない
    changed, _ = rows_to_tickets([_row(商品名="別の商品", お客様名="別人")])
    assert repo.sync_from_sheet(changed) == (0, 0)
    t = repo.get_ticket("Q1124-01")
    assert (t.product_name, t.customer_name) == ("デスク「ブナ」", "秘密 花子")
    reloaded = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    assert reloaded.get_ticket("Q1124-01").has_attachment is True


def test_sync_applies_hand_edits_from_sheet(tmp_seed_dir: Path, tmp_runtime_dir: Path) -> None:
    repo = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    repo.sync_from_sheet(rows_to_tickets([_row(カテゴリ="配送関連", 緊急度="高")])[0])
    edited = _row(
        カテゴリ="", 緊急度="低", 対応区分="FAQで回答", 担当="窓口担当",
        FAQ番号="FAQ-03", ステータス="完了",
    )  # fmt: skip
    assert repo.sync_from_sheet(rows_to_tickets([edited])[0]) == (0, 1)
    t = repo.get_ticket("Q1124-01")
    assert t.category == "配送関連"  # 空欄ではアプリの値を消さない
    assert (t.priority, t.handling_type, t.assigned_team, t.faq_id, t.status) == (
        "低", "FAQで回答", "窓口担当", "FAQ-03", "完了",
    )  # fmt: skip
    assert t.version == 2
    reloaded = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    assert reloaded.get_ticket("Q1124-01").status == "完了"


def test_sync_fills_photos_added_later(tmp_seed_dir: Path, tmp_runtime_dir: Path) -> None:
    repo = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    pending = _row(添付画像="添付確認中（残る場合は元メールを確認）")
    repo.sync_from_sheet(rows_to_tickets([pending])[0])
    fid = "1AbCdEfGhIjKlMnOpQrStUv"
    done = _row(添付画像URL=[f"https://drive.google.com/file/d/{fid}/view"])
    assert repo.sync_from_sheet(rows_to_tickets([done])[0]) == (0, 1)
    assert repo.get_ticket("Q1124-01").attachment_file_ids == [fid]


def test_bad_faq_id_in_sheet_does_not_drop_row() -> None:
    tickets, skipped = rows_to_tickets([_row(FAQ番号="faq3")])
    assert skipped == 0 and tickets[0].faq_id is None


@pytest.mark.parametrize(
    ("url", "token"), [("http://example.com/exec", "t"), ("https://example.com/exec", None)]
)
def test_sheet_sync_settings_are_validated(url: str, token: str | None) -> None:
    with pytest.raises(ValueError):
        Settings(SHEET_SYNC_URL=url, SHEET_SYNC_TOKEN=token)


class _FakeResponse:
    def __init__(self, body: str) -> None:
        self._body = body.encode("utf-8")

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def test_push_fields_sends_token_in_body(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: int) -> _FakeResponse:
        sent["url"], sent["method"], sent["body"] = req.full_url, req.get_method(), req.data
        return _FakeResponse('{"result": "updated", "written": ["category"], "rejected": []}')

    monkeypatch.setattr(sheet_tickets.urllib.request, "urlopen", fake_urlopen)
    res = sheet_tickets.push_fields("https://example.com/exec", "secret-token", "Q1", {"category": "配送関連"})
    assert res == {"result": "updated", "written": ["category"], "rejected": []}
    assert sent["method"] == "POST"
    assert "secret-token" not in sent["url"]  # 合言葉は URL に載せない
    assert json.loads(sent["body"]) == {"token": "secret-token", "ticket_id": "Q1", "fields": {"category": "配送関連"}}

    monkeypatch.setattr(sheet_tickets.urllib.request, "urlopen", lambda req, timeout: _FakeResponse('{"error": "unauthorized"}'))
    with pytest.raises(ValueError):
        sheet_tickets.push_fields("https://example.com/exec", "t", "Q1", {})


def test_sheet_endpoint_sends_only_filled_fields(
    tmp_seed_dir: Path, tmp_runtime_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient
    from helpdesk.config import get_settings
    from helpdesk.main import app

    monkeypatch.setenv("SEED_DATA_DIR", str(tmp_seed_dir))
    monkeypatch.setenv("TICKET_SEED_FILE", "tickets.json")
    monkeypatch.setenv("RUNTIME_DATA_DIR", str(tmp_runtime_dir))
    monkeypatch.setenv("SHEET_SYNC_URL", "")
    get_settings.cache_clear()
    calls: list[tuple[str, dict[str, str]]] = []
    with TestClient(app) as client:
        assert client.post("/api/v1/tickets/TKT-00000001/sheet").json()["result"] == "disabled"

        def fake_push(ticket_id: str, fields: dict[str, str]) -> dict[str, Any]:
            calls.append((ticket_id, fields))
            return {"result": "updated", "written": list(fields), "rejected": []}

        app.state.sheet_push = fake_push
        res = client.post("/api/v1/tickets/TKT-00000001/sheet")
        assert res.status_code == 200 and res.json()["result"] == "updated"
        # 空の項目（担当など）は送らない
        # 空の分類（担当など）は送らない。備考は空でも送る（スプシ側で消すため）
        assert calls == [("TKT-00000001", {"category": "配送関連", "priority": "中", "status": "未対応", "notes": ""})]

        def broken_push(ticket_id: str, fields: dict[str, str]) -> dict[str, Any]:
            raise OSError("network down")

        app.state.sheet_push = broken_push
        assert client.post("/api/v1/tickets/TKT-00000001/sheet").status_code == 503


def test_notes_and_mail_link_are_imported_and_synced(
    tmp_seed_dir: Path, tmp_runtime_dir: Path
) -> None:
    mail = "https://mail.google.com/mail/u/0/#inbox/abc123"
    row = _row(備考="写真は2枚目が分かりやすい", 元メールURL=["https://evil.example.com/x", mail])
    t = rows_to_tickets([row])[0][0]
    assert (t.notes, t.original_mail_url) == ("写真は2枚目が分かりやすい", mail)
    assert rows_to_tickets([_row(元メールURL=["http://mail.google.com/x"])])[0][0].original_mail_url is None

    repo = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    repo.sync_from_sheet([t])
    assert repo.sync_from_sheet(rows_to_tickets([_row(備考="お客様に電話済み")])[0]) == (0, 1)
    got = repo.get_ticket("Q1124-01")
    assert got.notes == "お客様に電話済み" and got.original_mail_url == mail  # 空欄のリンクは消さない
    # スプシの備考が空欄でも、アプリの備考は消さない（書き戻し前に消えるのを防ぐ）
    assert repo.sync_from_sheet(rows_to_tickets([_row()])[0]) == (0, 0)
    assert repo.get_ticket("Q1124-01").notes == "お客様に電話済み"


def test_notes_can_be_saved_and_cleared(tmp_seed_dir: Path, tmp_runtime_dir: Path) -> None:
    from helpdesk.domain.models import TicketUpdate

    repo = JsonTicketRepository(str(tmp_seed_dir), str(tmp_runtime_dir))
    repo.sync_from_sheet(rows_to_tickets([_row()])[0])
    t = repo.update_ticket("Q1124-01", TicketUpdate(version=1, notes="12/2 お客様に電話済み"))
    assert t.notes == "12/2 お客様に電話済み"
    t = repo.update_ticket("Q1124-01", TicketUpdate(version=2, notes=""))
    assert t.notes is None  # 空欄で保存したら消す
