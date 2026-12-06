import sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from eventkit.compat import normalize_actor

class PublicTests(unittest.TestCase):
    def test_legacy_and_preservation(self):
        event = {"user_id": "u1", "event_id": "e1"}
        self.assertEqual(normalize_actor(event), {"actor_id": "u1", "event_id": "e1"})
        self.assertEqual(event, {"user_id": "u1", "event_id": "e1"})

    def test_equal_and_conflicting(self):
        self.assertEqual(normalize_actor({"user_id": "u", "actor_id": "u"}), {"actor_id": "u"})
        with self.assertRaises(ValueError):
            normalize_actor({"user_id": "u", "actor_id": "v"})

    def test_invalid(self):
        for event in ({}, {"user_id": ""}, {"actor_id": None}):
            with self.subTest(event=event), self.assertRaises(ValueError):
                normalize_actor(event)

if __name__ == "__main__": unittest.main()
