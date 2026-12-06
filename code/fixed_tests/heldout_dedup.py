import copy, sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from eventkit.dedup import deduplicate

class HeldoutTests(unittest.TestCase):
    def test_preserves_contents_and_exact_ids(self):
        events = [{"event_id": " x ", "data": [1]}, {"event_id": "x"}, {"event_id": " x ", "data": [2]}]
        before = copy.deepcopy(events)
        result = deduplicate(events)
        self.assertEqual(result, before[:2])
        self.assertIsNot(result, events)
        self.assertEqual(events, before)

    def test_invalid(self):
        for value in (None, False, 1, "", " \t"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                deduplicate([{"event_id": value}])

    def test_non_adjacent(self):
        events = [{"event_id": str(i % 4), "v": i} for i in range(12)]
        self.assertEqual(deduplicate(events), events[:4])

if __name__ == "__main__": unittest.main()
