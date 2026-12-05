"""Split text into words."""
import re

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'-]*")


def tokenize(text):
    """Return the lower-cased words found in text."""
    return [m.group(0).lower() for m in _WORD.finditer(text)]


def normalize(word):
    """Strip trailing apostrophes and hyphens from a word."""
    return word.rstrip("'-")
