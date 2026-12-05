"""Counting helpers."""
from collections import Counter

from wordtally.tokenize import normalize, tokenize


def count_words(text, min_length=1):
    """Return a Counter of words with at least min_length characters."""
    words = (normalize(w) for w in tokenize(text))
    return Counter(w for w in words if len(w) >= min_length)


def top_words(counter, n=10):
    """Return the n most common words, ties broken alphabetically."""
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:n]
