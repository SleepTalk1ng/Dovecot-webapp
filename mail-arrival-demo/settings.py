import re
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from enum import StrEnum
from math import isfinite
from os import environ
from pathlib import Path

import httpx
from dotenv import dotenv_values


PROJECT_ROOT = Path(__file__).resolve().parent
FILE_ENVIRONMENT = {
    name: value for name, value in dotenv_values(PROJECT_ROOT / ".env").items() if value is not None
}


def environment_value(name: str, default: str = "", *, legacy_name: str | None = None) -> str:
    for source in (environ, FILE_ENVIRONMENT):
        if name in source:
            return source[name]
        if legacy_name is not None and legacy_name in source:
            return source[legacy_name]
    return default


def environment_flag(name: str, default: bool) -> bool:
    value = environment_value(name).strip().lower()
    if not value:
        return default
    if value in {"true", "1", "yes", "on"}:
        return True
    if value in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"{name}: ожидается логическое значение (true/false).")


def environment_timeout(name: str, default: float, *, legacy_name: str | None = None) -> float:
    message = f"{name}: ожидается положительный таймаут в секундах."
    try:
        timeout = float(environment_value(name, str(default), legacy_name=legacy_name))
    except ValueError:
        raise ValueError(message) from None
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError(message)
    return timeout


def _names(name: str, legacy_name: str, default: str = "") -> tuple[str, ...]:
    values = environment_value(name, default, legacy_name=legacy_name).split(",")
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


class DiscoveryMode(StrEnum):
    FILESYSTEM = "filesystem"
    USERDB = "userdb"
    MANUAL = "manual"


@dataclass(frozen=True)
class MailSettings:
    discovery_mode: DiscoveryMode
    users: tuple[str, ...]
    excluded_users: frozenset[str]
    mailboxes: frozenset[str]
    excluded_mailboxes: frozenset[str]
    sent_mailboxes: frozenset[str]
    discovery_interval: float

    def includes_user(self, user: str) -> bool:
        name = user.casefold()
        return "*" not in self.excluded_users and name not in self.excluded_users and (
            "*" in self.users or any(name == configured.casefold() for configured in self.users)
        )

    def includes_mailbox(self, mailbox: str) -> bool:
        name = mailbox.casefold()
        return "*" not in self.excluded_mailboxes and name not in self.excluded_mailboxes and (
            "*" in self.mailboxes or name in self.mailboxes
        )


def mail_settings() -> MailSettings:
    users = _names("MAIL_USERS", "WATCH_USERS", "*")
    mailboxes = _names("MAILBOXES", "WATCH_MAILBOXES", "*")
    if not users or not mailboxes:
        raise ValueError("MAIL_USERS и MAILBOXES: укажите список имён или *.")
    # Старые конфигурации с явным списком не требуют перечисления через Doveadm.
    default_mode = DiscoveryMode.USERDB if "*" in users else DiscoveryMode.MANUAL
    try:
        mode = DiscoveryMode(environment_value("MAIL_DISCOVERY_MODE", default_mode).strip().lower())
    except ValueError:
        raise ValueError("MAIL_DISCOVERY_MODE: ожидается filesystem, userdb или manual.") from None
    if mode is DiscoveryMode.MANUAL and any("*" in user or "?" in user for user in users):
        raise ValueError("MAIL_DISCOVERY_MODE=manual: укажите в MAIL_USERS имена пользователей без масок.")
    return MailSettings(
        discovery_mode=mode,
        users=users,
        excluded_users=frozenset(name.casefold() for name in _names("MAIL_EXCLUDED_USERS", "WATCH_EXCLUDED_USERS")),
        mailboxes=frozenset(name.casefold() for name in mailboxes),
        excluded_mailboxes=frozenset(name.casefold() for name in _names("MAIL_EXCLUDED_MAILBOXES", "WATCH_EXCLUDED_MAILBOXES")),
        sent_mailboxes=frozenset(name.casefold() for name in _names(
            "MAIL_SENT_MAILBOXES", "WATCH_SENT_MAILBOXES", "Sent,Sent Items,Sent Mail,Отправленные",
        )),
        discovery_interval=environment_timeout("MAIL_DISCOVERY_INTERVAL", 60, legacy_name="WATCH_DISCOVERY_INTERVAL"),
    )


@dataclass(frozen=True)
class WebhookSettings:
    url: str = field(repr=False)
    secret: str = field(repr=False)
    timeout: float
    max_retries: int
    state_file: Path | None


def webhook_settings() -> WebhookSettings | None:
    url = environment_value("CRM_WEBHOOK_URL").strip()
    if not url:
        return None
    try:
        endpoint = httpx.URL(url)
        if endpoint.scheme not in {"http", "https"} or not endpoint.host:
            raise ValueError
        if endpoint.port is not None and not 1 <= endpoint.port <= 65535:
            raise ValueError
    except (httpx.InvalidURL, ValueError):
        raise ValueError("CRM_WEBHOOK_URL: ожидается HTTP- или HTTPS-адрес CRM.") from None

    secret = environment_value("CRM_WEBHOOK_SECRET")
    if any(char in secret for char in "\r\n\x00") or secret != secret.strip():
        raise ValueError("CRM_WEBHOOK_SECRET: недопустимое значение HTTP-заголовка.")
    try:
        max_retries = int(environment_value("CRM_WEBHOOK_MAX_RETRIES", "3"))
        if max_retries < 0:
            raise ValueError
    except ValueError:
        raise ValueError("CRM_WEBHOOK_MAX_RETRIES: ожидается целое число не меньше 0.") from None

    state_file = environment_value("CRM_WEBHOOK_STATE_FILE").strip()
    return WebhookSettings(
        url=url, secret=secret, timeout=environment_timeout("CRM_WEBHOOK_TIMEOUT", 5.0),
        max_retries=max_retries, state_file=Path(state_file) if state_file else None,
    )


def search_timezone() -> timezone:
    offset = environment_value("SEARCH_UTC_OFFSET", "+05:00").strip()
    if not re.fullmatch(r"[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]", offset):
        raise ValueError("SEARCH_UTC_OFFSET: ожидается смещение в формате ±ЧЧ:ММ, например +05:00.")
    delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[4:]))
    return timezone(-delta if offset.startswith("-") else delta)


SEARCH_TIMEZONE = search_timezone()
