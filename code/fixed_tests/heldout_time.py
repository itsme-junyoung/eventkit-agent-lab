import sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from eventkit.times import to_utc

class HeldoutTests(unittest.TestCase):
    def test_date_rollover_and_fraction(self):
        self.assertEqual(to_utc("2026-01-01T00:15:00+05:30"), "2025-12-31T18:45:00Z")
        self.assertEqual(to_utc("2026-11-06T23:00:00.120000-03:00"), "2026-11-07T02:00:00.120000Z")
        self.assertEqual(to_utc("2026-11-06T01:02:03.000000+00:00"), "2026-11-06T01:02:03Z")

    def test_invalid(self):
        for value in ("2026-11-06", "bad", "", None, 123):
            with self.subTest(value=value), self.assertRaises(ValueError):
                to_utc(value)

if __name__ == "__main__": unittest.main()
