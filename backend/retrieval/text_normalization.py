"""Russian text normalization shared by indexing and query building.

The same function must be applied to ``chunks.text`` when the index is built
and to the user's question before MATCH, otherwise ё/е and punctuation
variants silently miss. Original chunk text is never modified: it stays the
source for evidence quotes, while ``text_norm`` is indexed.
"""

from __future__ import annotations

import re

MAX_QUERY_TOKENS = 32

# Procedural abbreviations that users type instead of full words.
ABBREVIATIONS = {
    "стр": "страница",
    "п": "пункт",
    "пп": "пункты",
    "гл": "глава",
    "разд": "раздел",
    "табл": "таблица",
    "прил": "приложение",
    "рис": "рисунок",
}

_SUFFIXES = (
    "ами", "ями", "ого", "его", "ому", "ему", "ыми", "ими",
    "ая", "яя", "ое", "ее", "ые", "ие", "ой", "ей", "ий", "ый",
    "ом", "ем", "ах", "ях", "ов", "ев", "ам", "ям", "ую", "юю",
    "а", "я", "о", "е", "ы", "и", "у", "ю", "ь",
)

_DASHES = re.compile(r"[‐-―−⸺⸻]")
_NON_WORD = re.compile(r"[^0-9a-zа-яё]+")
_FTS_OPERATORS = {"and", "or", "not", "near"}

# Function words carry no retrieval signal; keeping "кто"/"об"/"как" in the
# query forces OR fallback and floods results with unrelated chunks.
STOPWORDS = frozenset(
    """
    а без бы был была были было быть в во вот все всего всех вы где да даже
    для до его ее ей ему если есть еще же за здесь и из или им их к как какая
    какие каким какими каких когда кто ли либо мне много может можно мы на над
    надо нам нас наш не него нее нет ни ним них но ну о об один он она они оно
    от очень по под при про раз с со так также такой там те тем то того тоже
    тот ту тут у уже чем через что чтобы эта эти это этого этой этом этот я
    """.split()
)


def normalize_text(text: str) -> str:
    """Casefolds, folds ё→е and replaces punctuation with single spaces."""
    lowered = text.casefold().replace("ё", "е")
    lowered = _DASHES.sub(" ", lowered)
    lowered = lowered.replace("№", " номер ")
    return _NON_WORD.sub(" ", lowered).strip()


def tokenize(text: str) -> list[str]:
    """Tokens for FTS: expands abbreviations, drops stopwords, stems endings.

    Stemming is applied to the query only. Trimming a Russian ending to a
    >=4-letter stem makes the FTS prefix search match all word forms
    ("дисквалификация" -> "дисквалификац"* finds "дисквалификации").
    """
    tokens: list[str] = []
    for token in normalize_text(text).split():
        expanded = ABBREVIATIONS.get(token)
        if expanded:
            tokens.append(expanded)
            continue
        if len(token) < 2 and not token.isdigit():
            continue
        if token in _FTS_OPERATORS or token in STOPWORDS:
            continue
        tokens.append(_stem(token))
    return _dedupe(tokens)[:MAX_QUERY_TOKENS]


def build_match_query(tokens: list[str], *, operator: str = "AND") -> str | None:
    """Quoted prefix tokens joined by AND/OR; no raw user text ever reaches FTS."""
    quoted = [f'"{token}"*' for token in tokens if token]
    if not quoted:
        return None
    return f" {operator} ".join(quoted)


def _stem(token: str) -> str:
    if len(token) < 5 or token.isdigit():
        return token
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[: -len(suffix)]
    return token


def _dedupe(tokens: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        if token not in seen:
            seen.add(token)
            result.append(token)
    return result
