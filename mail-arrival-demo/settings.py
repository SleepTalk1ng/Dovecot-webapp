import re
from datetime import timedelta, timezone
from math import isfinite
from os import environ
from pathlib import Path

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


def environment_timeout(name: str, default: float) -> float:
    message = f"{name}: ожидается положительный таймаут в секундах."
    try:
        timeout = float(environment_value(name, str(default)))
    except ValueError:
        raise ValueError(message) from None
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError(message)
    return timeout


def search_timezone() -> timezone:
    offset = environment_value("SEARCH_UTC_OFFSET", "+05:00").strip()
    if not re.fullmatch(r"[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]", offset):
        raise ValueError("SEARCH_UTC_OFFSET: ожидается смещение в формате ±ЧЧ:ММ, например +05:00.")
    delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[4:]))
    return timezone(-delta if offset.startswith("-") else delta)


SEARCH_TIMEZONE = search_timezone()
DEFAULT_MAILBOX = environment_value("DEFAULT_MAILBOX", "INBOX")
if not DEFAULT_MAILBOX.strip():
    raise ValueError("DEFAULT_MAILBOX: требуется имя почтового ящика.")
