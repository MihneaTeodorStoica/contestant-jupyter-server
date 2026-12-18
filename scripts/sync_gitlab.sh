#!/usr/bin/env bash
# Mirror GitLab commits into a review-only branch. Never check out or execute
# upstream code, force-push unmerged work, or write to main.
set -euo pipefail

upstream_url="${UPSTREAM_URL:-https://gitlab.com/nitronlp/contestant-jupyter-server.git}"
baseline="${UPSTREAM_BASELINE:-c018575b5e58142e44cdd0055b75acab8151d135}"
branch=sync/gitlab-main
base_ref=refs/remotes/origin/main
upstream_ref=refs/remotes/gitlab/main

git fetch --no-tags origin refs/heads/main:"$base_ref"
git fetch --no-tags "$upstream_url" refs/heads/main:"$upstream_ref"
upstream=$(git rev-parse "$upstream_ref")
git merge-base --is-ancestor "$baseline" "$base_ref" ||
    { echo "Expected upstream baseline not found in GitHub main" >&2; exit 1; }
git merge-base --is-ancestor "$baseline" "$upstream" ||
    { echo "Upstream history no longer contains the expected baseline" >&2; exit 1; }

if git merge-base --is-ancestor "$upstream" "$base_ref"; then
    echo "GitHub main already contains GitLab $upstream"
    exit 0
fi

count=$(git rev-list --count "$base_ref..$upstream")
echo "$count unmerged upstream commits at $upstream"
git log --format='%h' "$base_ref..$upstream"

if [[ "${DRY_RUN:-false}" == true ]]; then
    echo "Dry run; no branch or PR changed."
    exit 0
fi

# Check for a previously created branch. Updates are fast-forward only unless
# the existing branch is already fully merged into main (safe to reuse).
line=$(git ls-remote --heads origin "refs/heads/$branch")
old=${line%%$'\t'*}
if [[ -n "$old" ]]; then
    git fetch --no-tags origin "refs/heads/$branch"
    if git merge-base --is-ancestor "$upstream" "$old"; then
        echo "Existing sync branch already contains this upstream tip."
    elif git merge-base --is-ancestor "$old" "$upstream"; then
        git push origin "$upstream:refs/heads/$branch"
    elif git merge-base --is-ancestor "$old" "$base_ref"; then
        git push --force-with-lease="refs/heads/$branch:$old" origin "$upstream:refs/heads/$branch"
    else
        echo "Sync branch has unmerged maintainer changes or upstream history was rewritten." >&2
        echo "Resolve/merge the existing PR before syncing again; refusing to overwrite it." >&2
        exit 1
    fi
else
    git push origin "$upstream:refs/heads/$branch"
fi

existing=$(gh pr list --repo "$GITHUB_REPOSITORY" --base main --head "$branch" \
    --state open --json url --jq '.[0].url // empty')
if [[ -n "$existing" ]]; then
    echo "Existing upstream PR: $existing"
else
    gh pr create --repo "$GITHUB_REPOSITORY" --base main --head "$branch" \
        --title "Sync upstream GitLab main" \
        --body "Review upstream commits from $upstream_url (main). This branch preserves their original Git history. Resolve any conflicts with the downstream runtime intentionally, review CI and merge using a normal merge commit (not squash/rebase). No release or auto-merge is triggered."
fi
