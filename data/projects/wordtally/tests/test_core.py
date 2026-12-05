import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wordtally.core import count_words, top_words  # noqa: E402


class CoreTests(unittest.TestCase):
    def test_count(self):
        counts = count_words("the cat and the hat")
        self.assertEqual(counts["the"], 2)

    def test_min_length(self):
        counts = count_words("a bb ccc", min_length=2)
        self.assertNotIn("a", counts)

    def test_top_ties(self):
        counts = count_words("b a b a c")
        self.assertEqual(top_words(counts, 2), [("a", 2), ("b", 2)])


if __name__ == "__main__":
    unittest.main()
