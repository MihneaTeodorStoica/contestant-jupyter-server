import unittest
from scripts.promote_runtime_aliases import Existing, plan_alias, version_tuple


class ReleaseAliasTests(unittest.TestCase):
    def setUp(self):
        self.desired = ["notebook-new", "proxy-new"]

    def test_numeric_version_ordering(self):
        self.assertGreater(version_tuple("1.10.0"), version_tuple("1.9.9"))
        with self.assertRaises(ValueError):
            version_tuple("1.4.0-rc.1")

    def test_new_and_existing_alias(self):
        self.assertEqual(plan_alias("1.4", "1.4.0", [None, None], self.desired), self.desired)
        current = [Existing("n", "1.4.0"), Existing("p", "1.4.0")]
        self.assertEqual(plan_alias("1.4", "1.4.1", current, self.desired), self.desired)
        self.assertEqual(plan_alias("stable", "1.5.0", current, self.desired), self.desired)

    def test_prevent_wrong_series(self):
        with self.assertRaises(ValueError):
            plan_alias("1.3", "1.3.0", [Existing("n", "1.4.0"), None], self.desired)

    def test_preserve_newer_alias(self):
        current = [Existing("n", "1.4.2"), Existing("p", "1.4.2")]
        self.assertEqual(plan_alias("1.4", "1.4.1", current, self.desired), ["n", "p"])
        self.assertEqual(plan_alias("stable", "1.3.0", current, self.desired), ["n", "p"])

    def test_reject_inconsistent_pair(self):
        with self.assertRaises(ValueError):
            plan_alias("stable", "1.4.0", [Existing("n", "1.5.0"), None], self.desired)

    def test_reject_same_version_different_digest(self):
        with self.assertRaises(ValueError):
            plan_alias("stable", "1.4.0", [Existing("wrong", "1.4.0"), None], self.desired)


if __name__ == "__main__":
    unittest.main()
