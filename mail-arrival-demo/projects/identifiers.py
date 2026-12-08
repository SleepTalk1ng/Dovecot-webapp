import re
import unicodedata


DASHES = str.maketrans("‐‑‒–—−", "------")


def normalize_identifier(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).translate(DASHES).upper().strip()
    return re.sub(r"[ \t]*-[ \t]*", "-", text)
