# Contestant Jupyter Server

This project gives a competition contestant a sandboxed JupyterLab environment
in their browser. They write a notebook, click **Submit**, and the
submission-proxy forwards the result to the judge backend for scoring.

It runs as two Docker containers on your machine:

| Container | What it does | Port |
| --- | --- | --- |
| `jupyter-server` | The JupyterLab notebook the contestant uses | `8888` |
| `submission-proxy` | Receives submissions and forwards them to the judge | `9000` |

You don't need to know Python or Docker internals to run this — just follow
the steps below in order.

---

## 1. Before you start

You need three things installed:

1. **Docker Desktop** (or Docker Engine on Linux) — install from
   [docker.com](https://www.docker.com/products/docker-desktop/).
2. **Docker Compose** — bundled with Docker Desktop. On Linux check with
   `docker compose version`.
3. **(Optional) NVIDIA GPU + drivers + the
   [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)**
   — only needed if you want notebooks to use a GPU. Skip this if you only
   have a CPU; see [Disabling GPU](#3-enabling-or-disabling-gpu) below.

---

## 2. One-time setup

Run these commands once, from the [contestant-jupyter-server/](.) folder.

### a. Create the shared Docker network

Both containers share an internal network called `nitro_net`. Create it once:

```bash
docker network create nitro_net
```

If the network already exists you'll see an error — that's fine, ignore it.

### b. Create the secret file

Docker Compose expects a secret file to exist before it will start the stack.
For local use the **contents don't matter** — an empty file is enough:

```bash
mkdir -p secrets
touch secrets/session_whitelist_bypass_key
```

(The proxy sends this key, and nothing else, when it downloads the task's
`pre_judging_script`, `test_data` and `train_data` for prejudging. During a live
competition the judge lets only this key read the hidden files. To prejudge
against a live competition, replace the empty file with the competition's
committee bot key. Ask whoever runs the backend.)

### c. Copy the templates

Both folders ship with `.example` / `.local` / `.remote` templates. Copy
them into the real filenames:

```bash
# Jupyter env (defaults are fine as-is):
cp jupyter-server/.env.example jupyter-server/.env

# Proxy env:
cp submission-proxy/.env.remote submission-proxy/.env   # hosted demo

# Contestant Python packages (minimal starter, build is fast):
cp jupyter-server/requirements_contestant.example.txt    jupyter-server/requirements_contestant.txt
cp submission-proxy/requirements_contestant.example.txt  submission-proxy/requirements_contestant.txt
```

A couple of things to know:

- Open [submission-proxy/.env](submission-proxy/.env) and edit the slugs to
  match your competition — see the next section.
- Add any extra packages your notebook needs to the two
  `requirements_contestant.txt` files. Whatever goes in the jupyter-server
  one should also go in the submission-proxy one **at the same versions** —
  otherwise the proxy can't deserialize what the notebook trained.

---

## 3. Linking to a specific competition

Open [submission-proxy/.env](submission-proxy/.env) and replace the two
placeholders:

```env
ORGANIZATION_SLUG=ORGANIZATION_SLUG_HERE
COMPETITION_SLUG=COMPETITION_SLUG_HERE
```

A **slug** is the URL-friendly name the backend uses for the organization or
competition — usually visible in the admin URL (e.g. `acme-corp` /
`ml-challenge-2026`). If you're unsure, ask the competition organizer.

After you change `.env`, restart the stack (see
[Running the stack](#4-running-the-stack)).

---

## 4. Running the stack

From the [contestant-jupyter-server/](.) folder, pick the line that matches
your hardware:

```bash
# CPU only (works everywhere):
docker compose up -d

# With NVIDIA GPU:
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

The GPU line requires the NVIDIA drivers and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
Verify it works with `docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi`.

> AMD / ROCm GPUs are not officially supported — run on CPU.

The first run builds both images, which can take a few minutes (longer the
more packages you add to `requirements_contestant.txt`). After that,
subsequent runs are fast. If you later change a Dockerfile or those
requirements files, add `--build` to force a rebuild.

Check that everything started cleanly:

```bash
docker compose logs -f
```

You're ready when you see lines like:

```
jupyter-server     | Network isolation active. Starting Jupyter...
submission-proxy   | Forwarding to: http://backend:8080
```

### Open JupyterLab

Visit **<http://localhost:8888>** in your browser, then log in with a
contestant account registered on the judge backend.

### Stopping the stack

```bash
docker compose down
```

---

## 5. Common problems

| Symptom | Likely cause / fix |
| --- | --- |
| `network nitro_net not found` | Run `docker network create nitro_net` once. |
| `Missing required environment variables` in proxy logs | One of `JUDGE_BASE_URL`, `ORGANIZATION_SLUG`, `COMPETITION_SLUG`, `JUPYTER_BASE_URL` is missing from [submission-proxy/.env](submission-proxy/.env). |
| `could not select device driver "nvidia"` | You started with the GPU overlay but don't have the NVIDIA Container Toolkit (or a GPU). Drop the `-f docker-compose.gpu.yml` flag — see [section 4](#4-running-the-stack). |
| Submissions fail with connection errors | The judge backend at `JUDGE_BASE_URL` isn't reachable from the proxy container. Double-check the URL and that the backend is running. |
| `failed to create secret … no such file or directory` | The file `secrets/session_whitelist_bypass_key` is missing. See [step 2b](#b-create-the-secret-file) — an empty file is fine. |
| `Nitro Judge refused this request because of its anti-cheat checks` | The competition uses anti-cheat, and the judge answered 480, 481 or 483. The proxy forwards the device ID from the judge's `Device` cookie, which the browser sends only to HTTPS hosts under `nitro-ai.org`. Open the judge in the same browser, follow its steps, then reload JupyterLab. `nitro-cli` in the terminal has no `Device` cookie, so it always gets this error in an anti-cheat competition. |

---

## What's in this folder

- [jupyter-server/](jupyter-server/) — the JupyterLab container (notebook UI,
  custom Submit button, network isolation).
- [submission-proxy/](submission-proxy/) — the proxy that forwards submissions
  to the judge backend.
- [sample_tasks/](sample_tasks/) — example notebooks you can run end-to-end.
- [integration-tests/](integration-tests/) — automated tests for the full
  contestant journey (see [its README](integration-tests/README.md)).
- [build-and-push.sh](build-and-push.sh) — packages both images for a specific
  organization + competition and pushes them to a registry. You only need
  this when deploying, not for local use. It downloads the competition's
  Python packages from the judge's public bucket, the file
  `<organization>/<competition>/requirements` that the judge writes from the
  Environment section of the Technical Setup tab. It writes them to both
  `requirements_contestant.txt` files, replacing what is there. It stops when
  the competition has no environment. The bucket is production by default.
  For the demo judge, run it with
  `PUBLIC_S3_DOMAIN_URL=https://s3-staging-public.nitro-ai.org`.
