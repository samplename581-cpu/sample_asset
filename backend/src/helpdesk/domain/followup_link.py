from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path
from urllib.parse import urlencode

from helpdesk.config import Settings

_KEY_FILE_NAME = "followup_link_secret"


def link_secret(settings: Settings) -> bytes:
    if settings.FOLLOWUP_LINK_SECRET:
        return settings.FOLLOWUP_LINK_SECRET.encode("utf-8")
    path = Path(settings.RUNTIME_DATA_DIR) / _KEY_FILE_NAME
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip().encode("utf-8")


def make_token(secret: bytes, ticket_id: str) -> str:
    return hmac.new(secret, ticket_id.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def verify_token(secret: bytes, ticket_id: str, token: str) -> bool:
    return hmac.compare_digest(make_token(secret, ticket_id), token)


def followup_url(settings: Settings, ticket_id: str) -> str:
    token = make_token(link_secret(settings), ticket_id)
    query = urlencode({"t": ticket_id, "k": token})
    return f"{settings.PUBLIC_BASE_URL.rstrip('/')}/followup.html?{query}"


def append_followup_footer(body: str, url: str) -> str:
    if url in body:
        return body
    return (
        f"{body.rstrip()}\n\n"
        "――――――――――――――――\n"
        "このお問い合わせについて追加でお伝えいただくことがあれば、\n"
        "次のページからお送りください（このメールへの返信は不要です）。\n"
        f"{url}\n"
    )
