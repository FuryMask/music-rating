"""Приоритет совпадений по названиям и именам исполнителей."""

SHORT_QUERY_LENGTH = 2
NO_MATCH = 4


def normalize_search(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").split())


def match_rank(query: str, name: str) -> int:
    """Точное совпадение, начало названия, начало слова, подстрока."""
    if not query:
        return NO_MATCH
    text = normalize_search(name)
    if text == query:
        return 0
    position = text.find(query)
    if position == -1:
        return NO_MATCH
    if position == 0:
        return 1
    while position != -1:
        if not text[position - 1].isalnum():
            return 2
        position = text.find(query, position + 1)
    return 3 if len(query) > SHORT_QUERY_LENGTH else NO_MATCH
