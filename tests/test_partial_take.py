"""A short partial take (a 45 s A1 left by a restart) doesn't block the full capture: it's replaced by a longer take, and
a whole take is never replaced."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from soundsquatch import partial_take


class PartialTake(unittest.TestCase):
    def test_partial_replaced(self):
        self.assertTrue(partial_take(45, 330, 332))  # 45 s of a 5:30 song, the full take now

    def test_whole_kept(self):
        self.assertFalse(partial_take(328, 330, 335))  # already whole: the house keeps one take
        self.assertFalse(partial_take(300, 330, 331))  # within 85%: a fade cut early still counts

    def test_shorter_new_take_never_replaces(self):
        self.assertFalse(partial_take(45, 330, 50))  # the new one is also a fragment

    def test_unknown_length_goes_by_the_new_take(self):
        self.assertTrue(partial_take(60, 0, 240))
        self.assertFalse(partial_take(230, 0, 240))

    def test_unreadable_file_is_not_a_take(self):
        self.assertTrue(partial_take(0, 330, 330))


if __name__ == "__main__":
    unittest.main()
