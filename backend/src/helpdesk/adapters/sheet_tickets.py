"""メール転記スプシ（GAS の doGet が返す JSON）からチケットを取り込む。

新しい受付番号は追加し、既にあるチケットはスプシで手直しされた分類・ステータス・添付写真を反映する。
アプリでの分類・ステータス変更は push_fields（doPost）でスプシに書き戻す。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

import pydantic

from helpdesk.domain.models import (
    _FAQ_ID_PATTERN,
    DRIVE_FILE_ID_PATTERN,
    Ticket,
    build_ticket_title,
)
from helpdesk.ports.ticket_repository import TicketRepository

logger = logging.getLogger("helpdesk.adapters.sheet_tickets")

_MAX_DESCRIPTION = 4000
_TIMEOUT_SECONDS = 15


def _text(row: dict[str, Any], key: str) -> str | None:
    value = row.get(key)
    text = "" if value is None else str(value).strip()
    return text or None


_DRIVE_HOSTS = {"drive.google.com", "docs.google.com"}
_DRIVE_ID_IN_PATH = re.compile(r"/d/([A-Za-z0-9_-]{10,100})")


def drive_file_ids(urls: Any) -> list[str]:
    """GAS が返す添付画像のリンクから、Google ドライブのファイルIDだけを取り出す。それ以外のURLは捨てる。"""
    ids: list[str] = []
    for url in urls if isinstance(urls, list) else []:
        parsed = urllib.parse.urlparse(str(url))
        if parsed.scheme != "https" or parsed.hostname not in _DRIVE_HOSTS:
            continue
        m = _DRIVE_ID_IN_PATH.search(parsed.path)
        file_id = m.group(1) if m else urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
        if DRIVE_FILE_ID_PATTERN.fullmatch(file_id) and file_id not in ids:
            ids.append(file_id)
    return ids[:10]


def mail_url(urls: Any) -> str | None:
    """GAS が返す元メールのリンクから、Gmail の https リンクだけを使う。"""
    for url in urls if isinstance(urls, list) else []:
        parsed = urllib.parse.urlparse(str(url))
        if parsed.scheme == "https" and parsed.hostname == "mail.google.com" and len(str(url)) <= 500:
            return str(url)
    return None


def row_to_ticket(row: dict[str, Any]) -> Ticket:
    """スプシ1行をTicketに変換する。不正な行は pydantic.ValidationError / ValueError を送出する。"""
    description = _text(row, "問い合わせ内容（要約）") or ""
    # shortcut: 4000字を超える本文は切り詰める。長文メールが多ければ要約を検討する
    description = description[:_MAX_DESCRIPTION]
    product_name = _text(row, "商品名")
    created_raw = _text(row, "受付日時")
    created_at = (
        datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
        if created_raw
        else datetime.now(UTC)
    )
    faq_id = _text(row, "FAQ番号")
    if faq_id and not re.fullmatch(_FAQ_ID_PATTERN, faq_id):
        faq_id = None  # 手入力の書き間違いで行ごと取り込めなくならないよう、FAQ番号だけ捨てる
    return Ticket.model_validate(
        {
            "ticket_id": _text(row, "受付番号"),
            "title": build_ticket_title(product_name, description),
            "description": description,
            "created_at": created_at,
            "customer_name": _text(row, "お客様名"),
            "customer_email": _text(row, "メールアドレス"),
            "order_number": _text(row, "注文番号"),
            "product_name": product_name,
            "category": _text(row, "カテゴリ"),
            "priority": _text(row, "緊急度"),
            "handling_type": _text(row, "対応区分"),
            "assigned_team": _text(row, "担当"),
            "faq_id": faq_id,
            "status": _text(row, "ステータス") or "未対応",
            "notes": (_text(row, "備考") or "")[:4000] or None,
            "original_mail_url": mail_url(row.get("元メールURL")),
            "has_attachment": _text(row, "添付画像") is not None,
            "attachment_file_ids": drive_file_ids(row.get("添付画像URL")),
            "version": 1,
        }
    )


def rows_to_tickets(rows: list[Any]) -> tuple[list[Ticket], int]:
    """変換できた行と、飛ばした行数を返す。ログには行番号だけを出す（値は個人情報を含むため出さない）。"""
    tickets: list[Ticket] = []
    skipped = 0
    for idx, row in enumerate(rows, start=2):  # スプシの2行目からデータ
        if not isinstance(row, dict) or not _text(row, "受付番号"):
            continue  # 空行
        try:
            tickets.append(row_to_ticket(row))
        except (pydantic.ValidationError, ValueError) as exc:
            skipped += 1
            logger.warning("Skipped sheet row %d: error_type=%s", idx, exc.__class__.__name__)
    return tickets, skipped


def fetch_rows(url: str, token: str) -> list[Any]:
    """doGet を呼んで行の配列を返す。URL に合言葉が含まれるので、URL はログに出さない。"""
    full_url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode({'token': token})}"
    # https 以外は Settings で拒否済み
    with urllib.request.urlopen(full_url, timeout=_TIMEOUT_SECONDS) as res:  # noqa: S310
        payload = json.loads(res.read().decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise ValueError("Unexpected sheet response")
    rows: list[Any] = payload["rows"]
    return rows


def push_fields(url: str, token: str, ticket_id: str, fields: dict[str, str]) -> dict[str, Any]:
    """GAS の doPost に、受付番号の行の分類・ステータスを書き換えてもらう。

    合言葉は URL ではなく本文で送る（URL はログに残りやすいため）。
    戻り値: {"result": "updated"|"not_found", "written": [...], "rejected": [...]}
    """
    body = json.dumps(
        {"token": token, "ticket_id": ticket_id, "fields": fields}, ensure_ascii=False
    ).encode("utf-8")
    req = urllib.request.Request(  # noqa: S310 — https 以外は Settings で拒否済み
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=_TIMEOUT_SECONDS) as res:  # noqa: S310
        payload = json.loads(res.read().decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("result") not in ("updated", "not_found"):
        raise ValueError("Unexpected sheet response")
    return {
        "result": payload["result"],
        "written": [str(x) for x in payload.get("written") or [] if isinstance(x, str)],
        "rejected": [str(x) for x in payload.get("rejected") or [] if isinstance(x, str)],
    }


async def run_sheet_sync(
    repository: TicketRepository, url: str, token: str, interval: int
) -> None:
    """interval 秒ごとにスプシを読み、新しいチケットの追加と、手直しされた項目の反映を続ける。"""
    while True:
        try:
            rows = await asyncio.to_thread(fetch_rows, url, token)
            tickets, skipped = rows_to_tickets(rows)
            added, updated = repository.sync_from_sheet(tickets)
            if added or updated or skipped:
                logger.info(
                    "Sheet sync: added=%d updated=%d skipped=%d", added, updated, skipped
                )
        except Exception as exc:
            logger.error("Sheet sync failed: error_type=%s", exc.__class__.__name__)
        await asyncio.sleep(interval)
