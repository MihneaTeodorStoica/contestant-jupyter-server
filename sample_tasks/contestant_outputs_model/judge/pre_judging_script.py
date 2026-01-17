# -*- coding: utf-8 -*-
import pandas as pd
import pickle

with open("contestant_output", "rb") as f:
    mlp = pickle.load(f)

x_test = pd.read_csv("test_data")
y_pred = mlp.predict(x_test[["input1","input2"]])

pd.DataFrame({"subtaskID":x_test["subtaskID"],"datapointID":x_test["datapointID"],"answer":y_pred}).to_csv("submission.csv", index=False)