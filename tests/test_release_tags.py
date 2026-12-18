import re
import subprocess
import tomllib
import unittest
from unittest.mock import patch
from pathlib import Path
from scripts.promote_runtime_aliases import Existing, SOURCE, digest_of, plan_alias, publish, version_tuple
from scripts.select_runtime_candidate import select, verify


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



class CandidateTests(unittest.TestCase):
    @patch("scripts.promote_runtime_aliases.subprocess.run")
    def test_only_manifest_not_found_is_missing(self, run):
        ref = "ghcr.io/test/image:1.4.1"
        for error in (f"ERROR: {ref}: not found", "manifest unknown"):
            run.return_value = subprocess.CompletedProcess([], 1, "", error)
            self.assertIsNone(digest_of(ref))
        for error in ("host not found", "credential helper not found", "unauthorized", "connection reset"):
            run.return_value = subprocess.CompletedProcess([], 1, "", error)
            with self.assertRaises(RuntimeError):
                digest_of(ref)

    @patch("scripts.select_runtime_candidate.digest_of")
    def test_prefers_existing_exact_tag(self, inspect):
        inspect.return_value = "sha256:" + "a" * 64
        self.assertEqual(select("image:1.4.1", "image:candidate"), ("image:1.4.1", False))
        inspect.assert_called_once_with("image:1.4.1")

    @patch("scripts.select_runtime_candidate.digest_of")
    def test_reuses_candidate_or_builds_only_if_missing(self, inspect):
        inspect.side_effect = [None, "sha256:" + "a" * 64]
        self.assertEqual(select("image:1.4.1", "image:candidate"), ("image:candidate", False))
        inspect.side_effect = [None, None]
        self.assertEqual(select("image:1.4.1", "image:candidate"), ("image:candidate", True))

    @patch("scripts.select_runtime_candidate.digest_of", side_effect=RuntimeError("unauthorized"))
    def test_registry_error_is_not_a_missing_tag(self, inspect):
        with self.assertRaises(RuntimeError):
            select("image:1.4.1", "image:candidate")

    @patch("scripts.select_runtime_candidate.time.sleep")
    @patch("scripts.select_runtime_candidate.digest_of")
    def test_wait_for_manifest_but_reject_wrong_digest(self, inspect, sleep):
        digest = "sha256:" + "a" * 64
        inspect.side_effect = [None, digest]
        verify("image:candidate", digest)
        sleep.assert_called_once()
        inspect.side_effect = ["sha256:" + "b" * 64]
        with self.assertRaises(ValueError):
            verify("image:candidate", digest)


class PublishRegressionTests(unittest.TestCase):
    def setUp(self):
        self.images = ["ghcr.io/test/notebook", "ghcr.io/test/proxy"]
        self.old = ["sha256:" + char * 64 for char in "ab"]
        self.new = ["sha256:" + char * 64 for char in "cd"]
        self.other = ["sha256:" + char * 64 for char in "ef"]
        self.tags = {}
        self.labels = {}
        self.writes = []
        for image, old, new, other in zip(self.images, self.old, self.new, self.other):
            for digest, version in [(old, "1.4.0"), (new, "1.4.1"), (other, "1.3.0")]:
                self.labels[f"{image}@{digest}"] = version
            for tag in ["1.4", "stable", "1.4.0"]:
                self.tags[f"{image}:{tag}"] = old
            for tag in ["1.3", "1.3.0"]:
                self.tags[f"{image}:{tag}"] = other

    def fake_label(self, ref, name):
        return SOURCE if name.endswith(".source") else self.labels[ref]

    def fake_create(self, args, **kwargs):
        self.assertEqual(args[:5], ["docker", "buildx", "imagetools", "create", "--prefer-index=false"])
        tag, source = args[-2:]
        self.tags[tag] = source.split("@")[1]
        self.writes.append(tag)

    def publish(self):
        with (
            patch("scripts.promote_runtime_aliases.digest_of", side_effect=self.tags.get),
            patch("scripts.promote_runtime_aliases.label_of", side_effect=self.fake_label),
            patch("scripts.promote_runtime_aliases.subprocess.run", side_effect=self.fake_create),
            patch("builtins.print"),
        ):
            publish("1.4.1", list(zip(self.images, self.new)))

    def test_patch_release_only_moves_current_minor_and_stable(self):
        self.publish()
        for image, old, new, other in zip(self.images, self.old, self.new, self.other):
            for tag in ["1.4.1", "1.4", "stable"]:
                self.assertEqual(self.tags[f"{image}:{tag}"], new)
            self.assertEqual(self.tags[f"{image}:1.4.0"], old)
            for tag in ["1.3", "1.3.0"]:
                self.assertEqual(self.tags[f"{image}:{tag}"], other)
        self.assertEqual(len(self.writes), 6)
        self.writes.clear()
        self.publish()
        self.assertEqual(self.writes, [])

    def test_exact_collision_fails_before_any_write(self):
        self.tags[f"{self.images[1]}:1.4.1"] = self.old[1]
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.writes, [])

    def test_resume_partial_promotion(self):
        self.tags[f"{self.images[0]}:1.4.1"] = self.new[0]
        self.tags[f"{self.images[0]}:1.4"] = self.new[0]
        self.publish()
        self.assertEqual(len(self.writes), 4)


if __name__ == "__main__":
    unittest.main()
