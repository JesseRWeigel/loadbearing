import math
import unittest

from loadbearing import stats


class WilsonTest(unittest.TestCase):
    def test_known_values(self):
        # Published Wilson score intervals at 95 percent, to four places.
        cases = [
            (5, 10, 0.2366, 0.7634),
            (0, 10, 0.0000, 0.2775),
            (10, 10, 0.7225, 1.0000),
            (1, 20, 0.0089, 0.2361),
            (19, 20, 0.7639, 0.9911),
        ]
        for successes, total, lo, hi in cases:
            with self.subTest(k=successes, n=total):
                got_lo, got_hi = stats.wilson(successes, total)
                self.assertAlmostEqual(got_lo, lo, places=4)
                self.assertAlmostEqual(got_hi, hi, places=4)

    def test_boundaries_are_not_degenerate(self):
        # The normal approximation reports a zero width interval at 0 and at n.
        # Reporting certainty from twenty observations would be the whole error
        # this project is trying not to make.
        lo, hi = stats.wilson(0, 20)
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 0.05)
        lo, hi = stats.wilson(20, 20)
        self.assertEqual(hi, 1.0)
        self.assertLess(lo, 0.95)

    def test_interval_narrows_with_n(self):
        wide = stats.wilson(5, 10)
        narrow = stats.wilson(50, 100)
        self.assertLess(narrow[1] - narrow[0], wide[1] - wide[0])

    def test_contains_point_estimate(self):
        for total in (7, 16, 32, 48):
            for successes in range(total + 1):
                lo, hi = stats.wilson(successes, total)
                self.assertLessEqual(lo, successes / total + 1e-12)
                self.assertGreaterEqual(hi, successes / total - 1e-12)

    def test_rejects_impossible_input(self):
        with self.assertRaises(ValueError):
            stats.wilson(3, 0)
        with self.assertRaises(ValueError):
            stats.wilson(11, 10)
        with self.assertRaises(ValueError):
            stats.wilson(-1, 10)

    def test_z_is_the_normal_quantile(self):
        # 2 * (1 - Phi(z)) == 0.05
        tail = 0.5 * math.erfc(stats.Z95 / math.sqrt(2.0))
        self.assertAlmostEqual(2 * tail, 0.05, places=9)


class NewcombeTest(unittest.TestCase):
    def test_perfect_separation_excludes_zero(self):
        lo, hi = stats.newcombe_difference(32, 32, 0, 48)
        self.assertGreater(lo, 0.0)
        self.assertLessEqual(hi, 1.0)

    def test_identical_arms_include_zero(self):
        lo, hi = stats.newcombe_difference(8, 16, 8, 16)
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 0.0)

    def test_antisymmetric(self):
        lo_a, hi_a = stats.newcombe_difference(9, 16, 3, 20)
        lo_b, hi_b = stats.newcombe_difference(3, 20, 9, 16)
        self.assertAlmostEqual(lo_a, -hi_b, places=12)
        self.assertAlmostEqual(hi_a, -lo_b, places=12)

    def test_contains_the_observed_difference(self):
        lo, hi = stats.newcombe_difference(9, 16, 3, 20)
        diff = 9 / 16 - 3 / 20
        self.assertLessEqual(lo, diff)
        self.assertGreaterEqual(hi, diff)

    def test_overlapping_small_samples_do_not_separate(self):
        # Two of three against one of three is not evidence of anything, and the
        # interval says so by straddling zero.
        lo, hi = stats.newcombe_difference(2, 3, 1, 3)
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 0.0)


class RoundingTest(unittest.TestCase):
    def test_six_places_as_text(self):
        self.assertEqual(stats.round6(1 / 3), "0.333333")
        self.assertEqual(stats.round6(0.0), "0.000000")
        self.assertEqual(stats.round6(1.0), "1.000000")

    def test_rate_of_empty_arm_is_zero(self):
        self.assertEqual(stats.rate(0, 0), 0.0)


if __name__ == "__main__":
    unittest.main()
