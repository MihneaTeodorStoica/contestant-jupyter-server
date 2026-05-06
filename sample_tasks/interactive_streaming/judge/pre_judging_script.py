"""Sample task: interactive streaming time-series prediction.

The judge has a hidden test series in ``test_data`` (columns ``t``, ``value``).
Each round it reveals the actual value at time ``t`` and asks the contestant
to predict the value at time ``t+1``. The contestant's model retains state
across rounds (it is loaded once and called repeatedly), so it can update
itself online as new actuals arrive.

Convention (documented for contestants):

* Round input: ``np.array([actual_value_at_time_t], dtype=float64)``.
* Round output: ``np.array([predicted_value_at_time_t+1], dtype=float64)``.
* No reward channel — the actual value sent on the next round is itself the
  feedback signal.

Submission rows are ``(subtaskID=0, datapointID=t+1, answer=prediction)``,
one per predicted timestep.
"""

import io

import numpy as np
import pandas as pd

from predictor import exchange

test = pd.read_csv("test_data")
values = test["value"].to_numpy(dtype=np.float64)

predictions: list[tuple[int, float]] = []   # (datapointID, prediction)

for t, actual in enumerate(values[:-1]):    # last timestep has no t+1 to predict
    buf = io.BytesIO()
    np.save(buf, np.array([actual], dtype=np.float64))
    response = exchange(buf.getvalue())

    pred = np.load(io.BytesIO(response), allow_pickle=False)
    if pred.shape != (1,):
        raise ValueError(f"Round {t}: expected shape (1,), got {pred.shape}")
    predictions.append((t + 1, float(pred[0])))

pd.DataFrame(
    [(0, dp_id, answer) for dp_id, answer in predictions],
    columns=["subtaskID", "datapointID", "answer"],
).to_csv("submission.csv", index=False)
