"""Small text helpers: normalisation that tolerates OCR confusions, and fuzzy matching."""
import re
from difflib import SequenceMatcher

# OCR at small sizes confuses these. Map them together before comparing so noise is not mistaken for a spelling error.
_CONFUSABLE = str.maketrans({"i": "l", "1": "l", "|": "l", "0": "o"})


def norm(s: str) -> str:
    """lowercase, alphanumerics only, OCR-confusables merged."""
    return re.sub(r"[^a-z0-9]", "", s.lower()).translate(_CONFUSABLE)


def plain(s: str) -> str:
    """lowercase alphanumerics only, no confusable merging (used where exact spelling matters)."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def fuzzy_contains(haystack: str, needle: str, threshold: float = 0.8) -> bool:
    h, n = norm(haystack), norm(needle)
    if not n:
        return False
    if n in h:
        return True
    L = len(n)
    for size in (L - 1, L, L + 1):
        if size <= 0:
            continue
        for i in range(0, max(1, len(h) - size + 1)):
            if ratio(h[i : i + size], n) >= threshold:
                return True
    return False


def strip_bullet(s: str) -> str:
    return re.sub(r"^[\W_]+", "", s).strip()
