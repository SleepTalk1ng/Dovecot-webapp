from typing import Annotated

from pydantic import AfterValidator, StringConstraints


_SYSTEM_FLAGS = frozenset({"ANSWERED", "DELETED", "DRAFT", "FLAGGED", "RECENT", "SEEN"})
_IMAP_ATOM_SPECIALS = frozenset('(){%*]"\\')


def _validate_flag(flag: str) -> str:
    if flag.startswith("\\"):
        if not flag.isascii() or flag[1:].upper() not in _SYSTEM_FLAGS:
            raise ValueError("Неизвестный системный флаг IMAP.")
    elif not (
        flag.isascii() and flag.isprintable() and " " not in flag and _IMAP_ATOM_SPECIALS.isdisjoint(flag)
    ):
        raise ValueError("Метка IMAP должна быть одним допустимым именем без пробелов.")
    return flag


SearchFlag = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    AfterValidator(_validate_flag),
]
