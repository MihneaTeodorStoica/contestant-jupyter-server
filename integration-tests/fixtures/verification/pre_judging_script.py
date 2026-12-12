"""Verification scorer — emits a deterministic single-row submission.

The prejudging stage's only job here is to prove that the full pipe works:
the proxy launched the sandbox, the sandbox unpickled (or passthrough'd) the
contestant's bytes, the helper round-tripped over the workdir, and we wrote
out a file that reaches the judge.

The actual score that the judge records is determined by the single
``answer`` value below — the matching ``ground_truth.csv`` carries the same
value, and the task's judging function returns ``answer`` verbatim. That
makes the integration test's assertion trivial: did the score we baked in
reach the judge?
"""

import pandas as pd

from predictor import exchange

# Round-trip through the sandbox once. We don't care what comes back (the
# contestant could have submitted any payload) — we just need to confirm the
# IPC channel is live before emitting the submission.
_ = exchange(b"")

# subtaskID and datapointID must align with ground_truth.csv so the judge's
# inner-join produces a non-empty `submission` DataFrame.
EXPECTED_SCORE = 42

pd.DataFrame(
    [{"subtaskID": 1, "datapointID": 0, "answer": EXPECTED_SCORE}]
).to_csv("submission.csv", index=False)
