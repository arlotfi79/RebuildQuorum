"""Command line entry point."""
import argparse
import sys
from collections import Counter

from wordtally._version import __version__
from wordtally.core import count_words, top_words


def main(argv=None):
    """Run the command line tool and return an exit status."""
    parser = argparse.ArgumentParser(prog="wordtally")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--min-length", type=int, default=1)
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    total = Counter()
    for name in args.files:
        with open(name, encoding="utf-8", errors="replace") as handle:
            total.update(count_words(handle.read(), args.min_length))
    for word, number in top_words(total, args.top):
        sys.stdout.write("%7d  %s\n" % (number, word))
    return 0
