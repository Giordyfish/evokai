"""Sending over SMTP (blocking: use a thread)."""

from __future__ import annotations

import contextlib
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NotSent(Exception):
    """The message certainly did not leave: sending it again is safe."""


class SmtpOutbound(BaseModel):
    """Where messages are sent (SMTP)."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1)
    port: int = 587
    starttls: bool = True
    ssl: bool = False
    username: str | None = None
    username_env: str | None = None
    password_env: str | None = None
    timeout_seconds: float = Field(default=20, gt=0, le=120)


def _open(cfg: SmtpOutbound) -> smtplib.SMTP:
    from evokai.connectors.base import secret

    context = ssl.create_default_context()
    kwargs: dict[str, Any] = {"timeout": cfg.timeout_seconds}
    if cfg.ssl:
        s: smtplib.SMTP = smtplib.SMTP_SSL(cfg.host, cfg.port, context=context, **kwargs)
    else:
        s = smtplib.SMTP(cfg.host, cfg.port, **kwargs)
    try:
        if cfg.starttls and not cfg.ssl:
            s.starttls(context=context)
        if cfg.password_env:
            user = cfg.username or secret(cfg.username_env, "SMTP", host=cfg.host.lower())
            s.login(user, secret(cfg.password_env, "SMTP", host=cfg.host.lower()))
    except BaseException:
        s.close()
        raise
    return s


def _bye(s: smtplib.SMTP) -> None:
    # The message was already taken or refused: how the connection ends changes nothing.
    with contextlib.suppress(Exception):
        s.quit()
    s.close()


def smtp_send(cfg: SmtpOutbound, msg: EmailMessage) -> None:
    """Send a message.

    Any other exception than ``NotSent`` means the connection was lost while the message was being
    handed over: the server may have taken it.

    Raises:
        NotSent: No connection, no login, or the server refused the message.
    """
    try:
        s = _open(cfg)
    except Exception as e:
        raise NotSent(getattr(e, "message", None) or f"no connection ({type(e).__name__})") from e
    try:
        refused = s.send_message(msg)
    except (
        smtplib.SMTPResponseException,
        smtplib.SMTPRecipientsRefused,
        smtplib.SMTPNotSupportedError,
    ) as e:
        raise NotSent(f"the server refused the message ({type(e).__name__})") from e
    finally:
        _bye(s)
    if refused:
        raise NotSent("the server refused a recipient")


def smtp_check_login(cfg: SmtpOutbound) -> None:
    """Log in without sending anything."""
    s = _open(cfg)
    try:
        s.noop()
    finally:
        _bye(s)
