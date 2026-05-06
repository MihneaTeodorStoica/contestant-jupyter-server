# -*- coding: utf-8 -*-
"""Sample model-task scorer.

Runs on the host (outside the nsjail sandbox). The contestant's pickled model
runs inside the sandbox, behind the ``predictor.exchange`` channel. We send
features as numpy bytes and expect predictions back the same way.
"""

import io

import numpy as np
import pandas as pd

from predictor import exchange

x_test = pd.read_csv("test_data")
features = x_test[["input1", "input2"]].to_numpy()

buf = io.BytesIO()
np.save(buf, features)
response = exchange(buf.getvalue())
y_pred = np.load(io.BytesIO(response), allow_pickle=False)

pd.DataFrame(
    {
        "subtaskID": x_test["subtaskID"],
        "datapointID": x_test["datapointID"],
        "answer": y_pred,
    }
).to_csv("submission.csv", index=False)
