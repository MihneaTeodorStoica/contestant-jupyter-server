# Integration tests

End-to-end journey tests for the contestant-jupyter-server stack.

Each test does the full round-trip: an admin creates a task on the judge
backend and uploads `pre_judging_script` + `test_data`, a contestant logs into
Jupyter and uploads + runs the notebook from one of the
[`sample_tasks`](../sample_tasks/) directories, then the contestant submits
through the submission-proxy. We assert the proxy response is 2xx — meaning
the prejudging stage executed end-to-end and the submission was forwarded to
the judge.

The tests deliberately avoid headless browsers / JSDOM. They speak to
JupyterLab's REST API for file management and the Jupyter kernel WebSocket
protocol directly to execute notebook cells.

## What you need running

1. **Judge backend** at `http://localhost:8080` (or set `JUDGE_BASE_URL`).
2. **Jupyter server** (this repo's `jupyter-server`) at `http://localhost:8888`.
3. **Submission proxy** (this repo's `submission-proxy`) at `http://localhost:9000`.
4. The judge backend must already have the seeded organisation/competition
   that owns the task we'll create. The defaults match the backend's e2e
   fixtures: `organization2` / `competition2`. Override with `TEST_ORG_SLUG`
   / `TEST_COMPETITION_SLUG` if your seed differs.

Every step (judge task setup, Jupyter login, submission) runs as the same
user. The Jupyter container hardwires `CONTESTANT_USERNAME` and rejects any
other login with "you may only use your own username", so multi-user
journeys aren't testable from one container. The default user is `admin` /
`administrator`. Plain-text passwords go to Jupyter (which hashes
server-side); we SHA256→base64 hash before calling the judge backend's
`/auth/login` directly.

## Run

```bash
npm install
cp .env.example .env       # edit if your stack isn't on the default ports
npm test
```

There are no defaults baked into the test code — every value listed in
`.env.example` is required, so a missing entry fails loud with a clear
error rather than silently running against `localhost`. CI can override
individual values via real environment variables (those take precedence
over `.env`).

To target a specific journey:

```bash
npx jest tests/csv-passthrough.test.ts
npx jest tests/simple-model.test.ts
npx jest tests/interactive-streaming.test.ts
```

Tests run serially (`--runInBand` / `maxWorkers: 1`) because each one mutates
shared judge backend state by creating a task. We delete the task in a
`finally` block, but a parallel run could still race on competition-level
limits.

## Configuration

All settings live in `.env` (gitignored). See
[`.env.example`](.env.example) for the full list with inline comments.

## Architecture

```
tests/                            jest test files (one per journey)
src/
  journey.ts                      shared orchestration (admin setup → contestant run → submit)
  config.ts                       env-driven configuration
  clients/
    judge.ts                      axios client for the judge backend
    jupyter.ts                    REST + WebSocket client for JupyterLab
    proxy.ts                      submission-proxy client
  helpers/
    hash.ts                       SHA-256 → base64 password hashing
    sample-tasks.ts               on-disk paths into ../sample_tasks/
    sleep.ts
```

## How the JupyterClient executes notebooks

JupyterLab's notebook execution is just a wrapper over the
[Jupyter Messaging Protocol](https://jupyter-client.readthedocs.io/en/stable/messaging.html).
We:

1. `PUT /api/contents/<path>` to upload the `.ipynb` and any data files.
2. `POST /api/sessions` with the notebook path; the response carries a
   kernel id.
3. Open `ws://<host>/api/kernels/<kid>/channels` with the same cookies +
   the `_xsrf` token in the `X-XSRFToken` header.
4. For each code cell, send an `execute_request` and listen for the
   matching `execute_reply` on the shell channel. Errors propagate as
   thrown `Error`s with the kernel traceback.
5. `DELETE /api/sessions/<sid>` to release the kernel.

This avoids spinning up a browser, JSDOM, Selenium, or Playwright while
still exercising the same code paths the real JupyterLab UI uses.
