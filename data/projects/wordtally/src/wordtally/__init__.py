"""wordtally: count words in text."""
from wordtally._version import __version__
from wordtally.core import count_words, top_words

__all__ = ["__version__", "count_words", "top_words"]
