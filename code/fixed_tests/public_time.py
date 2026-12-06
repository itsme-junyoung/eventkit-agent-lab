import sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from eventkit.times import to_utc

class PublicTests(unittest.TestCase):
    def test_offset(self):
        self.assertEqual(to_utc("2026-11-06T09:00:00+09:00"), "2026-11-06T00:00:00Z")

    def test_z(self):
        self.assertEqual(to_utc("2026-11-06T00:00:00Z"), "2026-11-06T00:00:00Z")

    def test_naive(self):
        with self.assertRaises(ValueError):
            to_utc("2026-11-06T09:00:00")

if __name__ == "__main__": unittest.main()
