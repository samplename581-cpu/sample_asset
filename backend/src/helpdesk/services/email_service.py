"""Email reply service.

Sends a plain-text reply email to a customer via SMTP.
Requires SMTP_HOST, SMTP_USER, SMTP_PASSWORD, SMTP_FROM to be set in config.
If SMTP_HOST is None the service raises ProviderError immediately so the
caller can surface a 503 to the UI.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from helpdesk.config import Settings
from helpdesk.domain.errors import ProviderError, ValidationError

logger = logging.getLogger("helpdesk")


class EmailService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def is_configured(self) -> bool:
        s = self._settings
        return bool(s.SMTP_HOST and s.SMTP_USER and s.SMTP_PASSWORD and s.SMTP_FROM)

    def _check_configured(self) -> None:
        s = self._settings
        missing = [
            name
            for name, val in [
                ("SMTP_HOST", s.SMTP_HOST),
                ("SMTP_USER", s.SMTP_USER),
                ("SMTP_PASSWORD", s.SMTP_PASSWORD),
                ("SMTP_FROM", s.SMTP_FROM),
            ]
            if not val
        ]
        if missing:
            raise ProviderError(
                f"メール送信が設定されていません。未設定の環境変数: {', '.join(missing)}"
            )

    def send_reply(self, *, to_address: str, subject: str, body: str) -> None:
        """Send a plain-text reply email.

        Raises:
            ValidationError: recipient address is empty.
            ProviderError: SMTP not configured or connection/send failed.
        """
        if not to_address:
            raise ValidationError("送信先メールアドレスがありません")

        self._check_configured()
        s = self._settings

        msg = EmailMessage()
        msg["From"] = s.SMTP_FROM
        msg["To"] = to_address
        msg["Subject"] = subject
        msg.set_content(body)

        try:
            if s.SMTP_USE_TLS:
                context = ssl.create_default_context()
                with smtplib.SMTP(s.SMTP_HOST, s.SMTP_PORT, timeout=15) as server:  # type: ignore[arg-type]
                    server.starttls(context=context)
                    server.login(s.SMTP_USER, s.SMTP_PASSWORD)  # type: ignore[arg-type]
                    server.send_message(msg)
            else:
                with smtplib.SMTP(s.SMTP_HOST, s.SMTP_PORT, timeout=15) as server:  # type: ignore[arg-type]
                    if s.SMTP_USER and s.SMTP_PASSWORD:
                        server.login(s.SMTP_USER, s.SMTP_PASSWORD)
                    server.send_message(msg)
        except smtplib.SMTPException as exc:
            # 例外メッセージに宛先が含まれることがあるため、種別だけを残す（G2）
            logger.error("SMTP error while sending reply: error_type=%s", type(exc).__name__)
            raise ProviderError("メール送信に失敗しました") from exc
        except OSError as exc:
            logger.error("Network error while sending reply: error_type=%s", type(exc).__name__)
            raise ProviderError("SMTPサーバーに接続できませんでした") from exc

        # 宛先・件名・本文はログに出さない（個人情報を含むため）
        logger.info("Reply sent via SMTP")
