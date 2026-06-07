"""Lightweight, language-agnostic title relevance.

Japanese titles can't be word-segmented without a heavy tokenizer, so we use
character-bigram coverage: of the bigrams in the query/require terms, how many
appear in the listing title. Robust for mixed JP + card numbers + rarity codes,
and cheap enough to run per listing.
"""
from __future__ import annotations

import re

# normalize full-width ASCII (０-９Ａ-Ｚ) to half-width so "３０８" == "308"
_FW = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_STRIP = re.compile(r"[\s　\-_/()\[\]{}【】「」、。,.:;!?★☆＋+|~〜]+")


def _norm(s: str) -> str:
    return _STRIP.sub("", (s or "").translate(_FW).lower())


def _bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def relevance(title: str, ref_terms: list[str]) -> float:
    """0..1 — fraction of the query's character bigrams present in the title."""
    ref = _norm(" ".join(t for t in ref_terms if t))
    if len(ref) < 2:
        return 1.0
    rb = _bigrams(ref)
    if not rb:
        return 1.0
    tb = _bigrams(_norm(title))
    return round(len(rb & tb) / len(rb), 2)
