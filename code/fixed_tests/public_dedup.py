import sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from eventkit.dedup import deduplicate

class PublicTests(unittest.TestCase):
    def test_first_and_order(self):
        events = [{"event_id": "b", "v": 1}, {"event_id": "a"}, {"event_id": "b", "v": 2}]
        self.assertEqual(deduplicate(events), events[:2])
        self.assertEqual(len(events), 3)

    def test_empty(self):
        self.assertEqual(deduplicate([]), [])

    def test_missing(self):
        with self.assertRaises(ValueError):
            deduplicate([{}])

if __name__ == "__main__": unittest.main()
