import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync_gitlab.sh"
BRANCH = "sync/gitlab-main"


class UpstreamSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.origin = self.root / "origin.git"
        self.upstream = self.root / "upstream"
        self.checkout = self.root / "checkout"
        self.env = os.environ.copy()
        self.env.update(GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com")
        self.git("init", "--bare", "-b", "main", str(self.origin))
        self.git("init", "-b", "main", str(self.upstream))
        self.commit(self.upstream, "baseline")
        baseline = self.git("rev-parse", "HEAD", cwd=self.upstream)
        self.git("push", str(self.origin), "main", cwd=self.upstream)
        self.git("clone", str(self.origin), str(self.checkout))
        self.commit(self.checkout, "downstream")
        self.git("push", "origin", "main", cwd=self.checkout)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text('#!/bin/sh\nif [ "$2" = list ]; then\n  printf "%s" "${EXISTING_PR:-}"\nelse\n  echo created >> "$GH_LOG"\nfi\n')
        gh.chmod(0o755)
        self.log = self.root / "gh.log"
        self.env.update(PATH=f"{bin_dir}:{self.env['PATH']}", GH_LOG=str(self.log),
                        UPSTREAM_URL=str(self.upstream), UPSTREAM_BASELINE=baseline,
                        GITHUB_REPOSITORY="test/repo", DRY_RUN="false")

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *args], cwd=cwd or self.root,
                                       env=self.env, text=True, stderr=subprocess.PIPE).strip()

    def commit(self, cwd, message):
        self.git("commit", "--allow-empty", "-m", message, cwd=cwd)

    def sync(self, **overrides):
        return subprocess.run(["bash", str(SCRIPT)], cwd=self.checkout,
                              env={**self.env, **overrides}, text=True,
                              capture_output=True, check=True).stdout

    def remote_branch(self):
        return self.git("ls-remote", "--heads", "origin", f"refs/heads/{BRANCH}",
                        cwd=self.checkout).split()

    def test_no_new_commits(self):
        self.assertIn("already contains", self.sync())
        self.assertFalse(self.remote_branch())
        self.assertFalse(self.log.exists())

    def test_dry_run_and_create_then_update(self):
        self.commit(self.upstream, "first upstream update")
        self.assertIn("Dry run", self.sync(DRY_RUN="true"))
        self.assertFalse(self.remote_branch())
        self.sync()
        self.assertEqual(self.remote_branch()[0], self.git("rev-parse", "HEAD", cwd=self.upstream))
        self.assertEqual(self.log.read_text().splitlines(), ["created"])
        self.commit(self.upstream, "second upstream update")
        self.assertIn("Existing upstream PR", self.sync(EXISTING_PR="https://example.com/pr"))
        self.assertEqual(self.remote_branch()[0], self.git("rev-parse", "HEAD", cwd=self.upstream))
        self.assertEqual(self.log.read_text().splitlines(), ["created"])

    def test_refuse_to_overwrite_unmerged_human_work(self):
        self.commit(self.upstream, "upstream")
        self.sync()
        self.git("fetch", "origin", BRANCH, cwd=self.checkout)
        self.git("switch", "-c", "review", "FETCH_HEAD", cwd=self.checkout)
        self.commit(self.checkout, "manual conflict resolution")
        self.git("push", "origin", f"HEAD:refs/heads/{BRANCH}", cwd=self.checkout)
        before = self.remote_branch()[0]
        self.commit(self.upstream, "new upstream")
        with self.assertRaises(subprocess.CalledProcessError):
            self.sync()
        self.assertEqual(self.remote_branch()[0], before)


if __name__ == "__main__":
    unittest.main()
