"""Term matching primitives shared by pipeline and lookup."""

from __future__ import annotations

import re

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_SIMPLE_RE = re.compile(r"[A-Za-z0-9_]+")
_SEP_RE = re.compile(r"[\s\-_.,;:/]")


def has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def is_simple_token(text: str) -> bool:
    return bool(_SIMPLE_RE.fullmatch(text))


def normalize_term(text: str) -> str:
    return _SEP_RE.sub("", text).lower()


def _replace(text: str, pattern: re.Pattern, correct: str) -> str:
    return pattern.sub(lambda _m: correct, text)


def try_replace(text: str, asr_text: str, correct_text: str, mode: str = "auto") -> tuple[str, str] | None:
    """Match asr_text in text and return (replaced_text, level).

    Levels: exact, casefold, normalized. Returns None when no match.
    Single Latin/alnum tokens require word boundaries to avoid substring damage.
    """
    if not asr_text or not correct_text:
        return None
    simple = is_simple_token(asr_text)
    boundary = (
        r"(?<![A-Za-z0-9_])" + re.escape(asr_text) + r"(?![A-Za-z0-9_])" if simple else None
    )

    # Level 1: exact
    if boundary is not None:
        pattern = re.compile(boundary)
        if pattern.search(text):
            return _replace(text, pattern, correct_text), "exact"
    elif asr_text in text:
        return text.replace(asr_text, correct_text), "exact"

    if mode == "exact":
        return None

    # Level 2: case-insensitive
    pattern = re.compile(boundary or re.escape(asr_text), re.IGNORECASE)
    if pattern.search(text):
        return _replace(text, pattern, correct_text), "casefold"

    # Level 3: normalized (wide-space match, CamelCase / CJK-Latin tolerant)
    text_norm = normalize_term(text)
    asr_norm = normalize_term(asr_text)
    if asr_norm and asr_norm in text_norm:
        sep = r"[\s\-_.,;:/]*"
        core_chars = [ch for ch in asr_text if not _SEP_RE.fullmatch(ch)]
        core = sep.join(re.escape(ch) for ch in core_chars)
        flexible_src = (
            (r"(?<![A-Za-z0-9_])" if simple else "")
            + core
            + (r"(?![A-Za-z0-9_])" if simple else "")
        )
        flexible = re.compile(flexible_src, re.IGNORECASE)
        if flexible.search(text):
            return flexible.sub(lambda _m: correct_text, text), "normalized"

    return None


def contains_term(text: str, term: str) -> bool:
    if not term:
        return False
    if is_simple_token(term):
        pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])", re.IGNORECASE)
        return bool(pat.search(text))
    return term.lower() in text.lower()


def try_replace_legacy(text: str, asr_text: str, correct_text: str, mode: str = "auto") -> str | None:
    """Old-style helper returning replaced text or None."""
    result = try_replace(text, asr_text, correct_text, mode)
    return result[0] if result is not None else None
