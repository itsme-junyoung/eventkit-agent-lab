import copy, sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from eventkit.compat import normalize_actor

class HeldoutTests(unittest.TestCase):
    def test_exact_identity_and_copy(self):
        event = {"actor_id": " u ", "metadata": {"n": 2}}
        before = copy.deepcopy(event)
        result = normalize_actor(event)
        self.assertEqual(result, before)
        self.assertIsNot(result, event)
        self.assertEqual(event, before)
        with self.assertRaises(ValueError):
            normalize_actor({"user_id": "u", "actor_id": " u "})

    def test_bad_present_values(self):
        for key in ("user_id", "actor_id"):
            for value in (" \t", 0, False, [], None):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    normalize_actor({"user_id": "ok", "actor_id": "ok", key: value})

    def test_legacy_unicode(self):
        self.assertEqual(normalize_actor({"user_id": "손준영", "x": 7}), {"actor_id": "손준영", "x": 7})

if __name__ == "__main__": unittest.main()
