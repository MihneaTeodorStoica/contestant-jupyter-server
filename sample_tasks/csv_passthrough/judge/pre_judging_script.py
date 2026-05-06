"""Sample task: CSV passthrough.

The contestant submits a finished ``submission.csv`` directly (no model). The
sandbox auto-detects this — it tries cloudpickle.loads on contestant_output,
fails (it's just CSV bytes), and falls back to passthrough mode where every
``exchange`` returns the original bytes.

So the scorer just calls ``exchange`` once and writes the bytes out as
``submission.csv``. We add a minimal sanity check on the column names so a
malformed CSV fails clearly rather than reaching the judge.
"""

import io

import pandas as pd

from predictor import exchange

REQUIRED_COLUMNS = {"subtaskID", "datapointID", "answer"}

csv_bytes = exchange(b"")  # input ignored in passthrough mode

df = pd.read_csv(io.BytesIO(csv_bytes))
missing = REQUIRED_COLUMNS - set(df.columns)
if missing:
    raise ValueError(f"submission CSV is missing required columns: {sorted(missing)}")

# Forward verbatim — preserves whatever rounding/formatting the contestant chose.
with open("submission.csv", "wb") as f:
    f.write(csv_bytes)
