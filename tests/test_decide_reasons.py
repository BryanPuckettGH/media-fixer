"""The duplicate reason never shows two bitrates that read the same.

Run: python3 -B -m unittest tests.test_decide_reasons -v
"""
import unittest

from tests.test_decide import GB, dup_groups, make_nfo, make_unit, reasons, run

NFO = dict(imdb="tt0268978", title="A Beautiful Mind", year=2001)


def removal_reason(low_mbps, low_size, high_mbps, high_size):
    low = make_unit("A Beautiful Mind (2001) 1080p", nfo=make_nfo(**NFO), mbps=low_mbps,
                    size=low_size)
    high = make_unit("A Beautiful Mind (2001) 1080p BluRay", nfo=make_nfo(**NFO),
                     mbps=high_mbps, size=high_size)
    _, groups, _ = run([low, high])
    group = dup_groups(groups)[0]
    assert group.keeper_id == high.id, group.keeper_id
    return reasons(group)[low.id]


class LowerBitrateReasonTests(unittest.TestCase):
    def test_bitrates_that_differ_when_rounded_are_unchanged(self):
        self.assertEqual(removal_reason(4.1, 6 * GB, 9.8, 5 * GB),
                         "same 1080p quality but lower bitrate (4.1 vs 9.8 Mb/s)")

    def test_same_rounded_bitrate_says_how_much_smaller_the_file_is(self):
        text = removal_reason(0.06, GB, 0.14, 2 * GB)
        self.assertEqual(text, "about 50% smaller file, same 1080p quality")
        self.assertNotIn("0.1 vs 0.1", text)

    def test_same_rounded_bitrate_without_a_smaller_file_uses_more_decimals(self):
        text = removal_reason(0.06, 3 * GB, 0.14, 2 * GB)
        self.assertEqual(text, "same 1080p quality but lower bitrate (0.06 vs 0.14 Mb/s)")

    def test_same_rounded_bitrate_and_size_uses_more_decimals(self):
        text = removal_reason(0.06, 2 * GB, 0.14, 2 * GB)
        self.assertEqual(text, "same 1080p quality but lower bitrate (0.06 vs 0.14 Mb/s)")


if __name__ == "__main__":
    unittest.main()
