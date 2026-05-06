"""Sample task: simple regression model.

The contestant cloudpickles a callable that maps a numpy array of features
(``[N, 1]``) to a numpy array of predictions (``[N]``). The scorer sends the
test features once via ``exchange`` and forwards the predictions to the
judge as ``submission.csv``.
"""

import io

import numpy as np
import pandas as pd

from predictor import exchange

test = pd.read_csv("test_data")
features = test[["x"]].to_numpy(dtype=np.float64)

buf = io.BytesIO()
np.save(buf, features)
response = exchange(buf.getvalue())

predictions = np.load(io.BytesIO(response), allow_pickle=False)
if predictions.shape != (len(test),):
    raise ValueError(
        f"Expected predictions of shape ({len(test)},), got {predictions.shape}"
    )

pd.DataFrame(
    {
        "subtaskID":   test["subtaskID"],
        "datapointID": test["datapointID"],
        "answer":      predictions,
    }
).to_csv("submission.csv", index=False)
