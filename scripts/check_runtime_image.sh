#!/usr/bin/env bash
# Shared local checks for the PR preflight and tagged publishing workflow.
set -euo pipefail

REF="${1:?image reference required}"
KIND="${2:?image kind required}"
VERSION="${3:?version required}"
GITHUB_SHA="${4:?revision required}"
[[ "$KIND" == notebook || "$KIND" == proxy ]]

# Verify OCI identity
test "$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.source" }}' "$REF")" = \
  "https://github.com/MihneaTeodorStoica/contestant-jupyter-server"
test "$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.version" }}' "$REF")" = "$VERSION"
test "$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$REF")" = "$GITHUB_SHA"

# Runtime imports and dependency consistency
command=imports
if test "$KIND" = notebook; then command=notebook-imports; fi
docker run --rm --entrypoint python -v "$PWD/tests:/tests:ro" \
  -v "$PWD/pyproject.toml:/pyproject.toml:ro" \
  "$REF" /tests/runtime_smoke.py "$command"
docker run --rm --entrypoint python "$REF" -m pip check

# Notebook extension discovery
if [[ "$KIND" == notebook ]]; then
  docker run --rm --entrypoint bash "$REF" -lc '
    jupyter labextension list 2>&1 | sed -r "s/\x1B\[[0-9;]*[mK]//g" | tee /tmp/labextensions
    grep -E "submit-judge-extension v0\.1\.0 +enabled +OK" /tmp/labextensions &&
    colab_version=$(python -c "from importlib.metadata import version; print(version(\"jupyterlab-colab\"))") &&
    grep -F "jupyterlab-colab v${colab_version} " /tmp/labextensions | grep -E " +enabled +OK" &&
    test -r /etc/jupyter/task_files_handler.py &&
    jupyter kernelspec list --json | python -c "import json,sys; assert \"google-colab\" in json.load(sys.stdin)[\"kernelspecs\"]"
  '
fi

# Proxy nsjail predictor
if [[ "$KIND" == proxy ]]; then
  docker run --rm --cap-add SYS_ADMIN \
    --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
    --entrypoint python -v "$PWD/tests:/tests:ro" \
    "$REF" /tests/runtime_smoke.py nsjail
fi
