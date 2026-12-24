# Nitro Contestant Runtime

The owned, reproducible runtime used by Nitro AI contestant notebooks and the
submission proxy. This repository retains the history and AGPL-3.0 license of
the original `nitronlp/contestant-jupyter-server` project.

## Published interfaces

Python 3.12 applications can install the shared scientific/ML runtime or the
same runtime plus the notebook UI:

```bash
pip install .
pip install ".[notebook]"
```

The package contains dependency metadata only; it intentionally installs no
importable `nitro_contestant_runtime` module.

The matching Linux/AMD64 fallback containers are:

```text
ghcr.io/mihneateodorstoica/nitro-contestant-notebook:1.4.1
ghcr.io/mihneateodorstoica/nitro-submission-proxy:1.4.1
```

The minor-series alias (e.g. `1.4`) and `stable` are promoted only after both exact images pass the shared
runtime, proxy, Jupyter base-path, and cross-image cloudpickle checks. Older
release reruns cannot roll aliases back. Exact version tags are immutable.

## Runtime contract

Based on [Contestant Cloud c018575b](https://gitlab.com/nitronlp/contestant-jupyter-server/-/tree/c018575b5e58142e44cdd0055b75acab8151d135).
The notebook builds the upstream submission extension. Both images include
PyTorch, torchvision, torchaudio, Transformers, scikit-learn, CatBoost,
XGBoost, LightGBM, Optuna, NumPy, pandas, Polars, PyArrow, SciPy,
statsmodels, OpenCV, spaCy, librosa and the other pins in `pyproject.toml`.
The PyTorch 2.15 build uses CUDA 13.2. GPU use requires a compatible host
driver and container configuration.

The notebook keeps the upstream `/home/jovyan` home, `/opt/conda` runtime,
custom OAuth login, base-path entrypoint, and outbound network isolation. It
accepts the base path as its first argument and exposes Jupyter on port 8888.
Both `PROXY_URL` and `NITRO_SUBMISSION_PROXY_URL` point at the submission proxy;
`PROXY_URL_CLIENT` is the browser-visible URL.

The notebook also includes [JupyterLab Colab 0.2.0](https://github.com/MihneaTeodorStoica/jupyterlab-colab).
Its Google sign-in requires a local, single-user Jupyter server with standard
authentication. The isolated Nitro OAuth server does not meet those requirements.
Installing the package does not grant network access or authorize a Google account.

The proxy keeps the Python 3.12/nsjail prejudging sandbox, cache and API
contract, and exposes `/health` and the proxy API on port 9000. Required proxy
settings are `JUDGE_BASE_URL`, `ORGANIZATION_SLUG`, `COMPETITION_SLUG`, and
`JUPYTER_BASE_URL`.

## Local stack

```bash
docker network create nitro_net
cp jupyter-server/.env.example jupyter-server/.env
cp submission-proxy/.env.remote submission-proxy/.env
docker compose up --build
```

Edit the organization, competition, judge, and Jupyter URLs in
`submission-proxy/.env` before connecting to a real competition. Add
`docker-compose.gpu.yml` when the NVIDIA Container Toolkit is available:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

A **slug** is the URL-friendly name the backend uses for the organization or
competition — usually visible in the admin URL (e.g. `acme-corp` /
`ml-challenge-2026`). If you're unsure, ask the competition organizer.

The same file holds `SESSION_WHITELIST_BYPASS_KEY`. For local use, leave it
empty. The proxy sends this key, and nothing else, when it downloads the task's
`pre_judging_script`, `test_data` and `train_data` for prejudging. During a live
competition the judge lets only this key read the hidden files. To prejudge
against a live competition, set it to the competition's committee bot key. Ask
whoever runs the backend.

When prejudging passes, the proxy sends a proof with the submission, in the
`x-nitro-pre-judging-proof` header: the SHA-256 of the task's
`pre_judging_script`. The judge refuses a submission to a task with a
pre-judging script that does not carry this proof. So a task with a
pre-judging script takes submissions only through the proxy.

After you change `.env`, restart the stack (see
[Running the stack](#4-running-the-stack)).

---

## 4. Running the stack

`pyproject.toml` is the only hand-edited dependency input. `uv.lock` is the
tracked lock. Docker generates both hashed requirements exports from it at
build time:

```bash
uv lock
RUNTIME_VERSION=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
docker build --build-arg RUNTIME_VERSION="$RUNTIME_VERSION" --target notebook -t nitro-contestant-notebook .
docker build --build-arg RUNTIME_VERSION="$RUNTIME_VERSION" --target proxy -t nitro-submission-proxy .
```

Both targets share the hash-verified ML packages. The notebook adds its
Jupyter dependencies. Both install the local metadata package with `--no-deps`.

## Dependency updates

Dependabot checks the root uv project's direct dependencies, the submission extension's npm manifest and lock, the root Dockerfile, and GitHub Actions weekly. Routine Python updates are patch-only; the PyTorch family is grouped separately. npm and Actions allow minor and patch releases. Docker permits patch and digest refreshes within the current interpreter lines (Python 3.12 and Node 22). Major upgrades, Python minor upgrades and ordinary transitive lock refreshes require a deliberate maintainer PR. Security alerts still need review, including when a compatible patch is not available.

For Python PRs, Dependabot updates `pyproject.toml` and/or `uv.lock`. CI checks the
lock with `uv lock --check`. The Docker build exports both requirements sets from
that lock without re-resolving and installs them with `--require-hashes`. The
submission extension still uses `npm ci`.

Review CPython 3.12 Docker updates and test both images before release. Exercise
extra care with coupled PyTorch, torchvision and torchaudio updates.

The Docker Compose files build local targets rather than reference registry
images. OS packages installed with apt, the nsjail Git tag, downloaded model
assets, and tool versions specified as workflow inputs are not covered by
these Dependabot jobs and still require manual review.

## Publishing a release

Update the project version in `pyproject.toml`, refresh `uv.lock`, and merge the
release commit into main before tagging that commit as `vX.Y.Z`. The publish
workflow accepts only matching stable semantic-version tags on commits reachable
from main; select the tag, not a branch, for a manual publish retry. PyPI
publication runs only after both container images and their public tags have
passed verification. A tag-based retry also retries PyPI safely, skipping files
already published. The version and OCI labels are derived from the project
metadata. Unversioned local Docker builds default to the OCI version label
`unknown`; pass `RUNTIME_VERSION` as shown above to label them explicitly.

The historical `v1.4.0` tag was created outside main. Its already-published
exact images and Git tag are intentionally not rewritten; main now carries
the same package version and the release guard prevents this from recurring.
Release PRs from `release/*` branches build and smoke-test both images without
pushing them or publishing to PyPI. Wait for those checks before merging and
creating the release tag. For 1.4.1, after merging the PR:

```bash
git switch main
git pull --ff-only
git tag v1.4.1
git push origin v1.4.1
```

Check that the Publish runtime workflow succeeds before relying on the new
release. Exact GHCR tags are never overwritten by the workflow.
