import re
import tomllib
import unittest
from pathlib import Path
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


class PythonABITests(unittest.TestCase):
    def test_base_images_match_runtime_abi(self):
        root = Path(__file__).resolve().parents[1]
        project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
        abi = re.fullmatch(r">=(\d+)\.(\d+),<(\d+)\.(\d+)", project["requires-python"])
        self.assertIsNotNone(abi)
        major, minor, next_major, next_minor = map(int, abi.groups())
        self.assertEqual((next_major, next_minor), (major, minor + 1))
        version = f"{major}.{minor}"
        dockerfile = (root / "Dockerfile").read_text()
        tags = re.findall(r"^FROM python:([^@\s]+)@sha256:[0-9a-f]{64}", dockerfile, re.M)
        self.assertEqual(len(tags), 1)
        self.assertRegex(tags[0], rf"^{re.escape(version)}(?:[.-]|$)")
        tags = re.findall(
            r"^FROM quay\.io/jupyter/base-notebook:([^@\s]+)@sha256:[0-9a-f]{64}",
            dockerfile, re.M,
        )
        self.assertEqual(len(tags), 2)
        for tag in tags:
            self.assertRegex(tag, rf"^python-{re.escape(version)}(?:[.-]|$)")
        self.assertIn(f"/usr/local/lib/python{version}/site-packages", dockerfile)
        bases = re.findall(r"^FROM (quay\.io/jupyter/base-notebook:[^\s]+) AS (?:extension|notebook)$", dockerfile, re.M)
        self.assertEqual(len(bases), 2)
        self.assertEqual(bases[0], bases[1], "Extension and notebook must use the same pinned base")

    def test_node_build_image_stays_on_22(self):
        dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        self.assertRegex(dockerfile, r"(?m)^FROM node:22(?:[.-][^\s]*)(?:@sha256:[0-9a-f]{64})? AS node$")


if __name__ == "__main__":
    unittest.main()
