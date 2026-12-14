_KEYWORD_EDGE_PUNCTUATION = ".,;:!?()[]{}\"'«»„“”‘’…–—"
_KEYWORD_STOP_WORDS = frozenset("""
    а б без бы был была были было в во вот все всё вы да даже для до его ее её если еще ещё ж же за
    здесь и из из-за из-под или им их к как ко когда ли либо ль меня мы на над нас не него нее неё нет ни но
    о об обо от по под при про с со себя так там то того тоже только тут у уже хоть хотя
    чем через что чтобы это этот я
    a an and are as at be but by for from in is it of on or that the to was were with
""".split())
_KEYWORD_ABBREVIATIONS = {"IT", "ПО"}


def normalize_keywords(keywords: str | None) -> tuple[str, ...] | None:
    """Возвращает None без фильтра и пустой кортеж для запроса без значимых слов."""
    if not keywords or not keywords.strip():
        return None

    terms: dict[str, str] = {}
    for token in keywords.split():
        term = token.strip(_KEYWORD_EDGE_PUNCTUATION)
        normalized = term.casefold()
        if term and (normalized not in _KEYWORD_STOP_WORDS or term in _KEYWORD_ABBREVIATIONS):
            terms.setdefault(normalized, term)
    return tuple(terms.values())
