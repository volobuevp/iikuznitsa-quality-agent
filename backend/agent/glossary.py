"""Etapa 2.3 (GLM): subject glossary for Russian procedural abbreviations.

Only aids retrieval: on a weak first pass the orchestrator retries with
expansions appended. It never widens what an answer may claim — the drafter
quotes only actual corpus fragments, and the verifier re-checks them.
"""

from __future__ import annotations

import re

from backend.retrieval.text_normalization import normalize_text

# Abbreviation -> canonical expansions, lowercase normalized forms.
# Only terms that actually occur in the regulation corpus.
DOMAIN_TERMS: dict[str, tuple[str, ...]] = {
    "рп": ("руководитель проекта",),
    "тд": ("техническая дирекция",),
    "ткп": ("технико-коммерческое предложение",),
    "иб": ("информационная безопасность",),
    "ам": ("аккаунт менеджер",),
    "аис": ("система управления проектами",),
    "гп": ("генеральный подрядчик",),
}

# Domain synonyms for the retry pass only: users say "готовится расчёт",
# the regulations say "сроки выдачи" / "оценка" — never auto-expanding the
# user's first question keeps search results predictable.
DOMAIN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "расчет": ("сроки выдачи",),
    "оценка": ("расчет",),
}

_TOKEN = re.compile(r"[0-9а-яёa-z]+", re.IGNORECASE)


def find_domain_terms(text: str) -> dict[str, tuple[str, ...]]:
    """Abbreviations met in this text, with their expansions."""
    normalized = normalize_text(text)
    tokens = _TOKEN.findall(normalized)
    return {token: DOMAIN_TERMS[token] for token in tokens if token in DOMAIN_TERMS}


def augment_query(text: str) -> str | None:
    """Question with glossary/synonym expansions appended, or None if nothing to add."""
    normalized = normalize_text(text)
    tokens = _TOKEN.findall(normalized)
    expansions = [
        form
        for token in tokens
        for forms in (DOMAIN_TERMS.get(token), DOMAIN_SYNONYMS.get(token))
        if forms
        for form in forms
    ]
    if not expansions:
        return None
    return f"{text} {', '.join(expansions)}"
