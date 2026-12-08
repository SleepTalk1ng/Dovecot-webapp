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


DEFAULT_MAILBOX = environment_value("DEFAULT_MAILBOX", "INBOX")
if not DEFAULT_MAILBOX.strip():
    raise ValueError("DEFAULT_MAILBOX: укажите имя почтового ящика.")
