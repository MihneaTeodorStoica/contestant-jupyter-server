# Upstream GitLab sync

The [upstream repository](https://gitlab.com/nitronlp/contestant-jupyter-server)
is checked daily at 06:17 UTC (or manually through **Actions → Sync upstream
GitLab → Run workflow**). Select main; use the dry-run option to inspect
pending changes without making a branch or PR.

The workflow checks commit ancestry, not timestamps. New commits on GitLab's
main are mirrored to the review branch `sync/gitlab-main` and a pull request
is opened or reused against GitHub main. It does not publish images, merge
the PR, execute upstream code, or directly modify main.

Merge the upstream PR using a regular merge commit so the original GitLab
commit ancestry is retained. The downstream project has a different runtime
and may conflict with upstream; resolve those conflicts manually and review
the CI checks. The job refuses to overwrite an unmerged, divergent sync
branch (including manual conflict resolutions).

**Setup:** Enable **Settings → Actions → General → Workflow permissions →
Allow GitHub Actions to create and approve pull requests** if the repository
doesn't already allow it. The job only creates PRs; it never approves them.
GitHub can require manual approval of CI runs created by a workflow token;
use the PR's approval banner after reviewing the upstream changes. No
personal access token or GitLab credentials are required for the public
upstream.
