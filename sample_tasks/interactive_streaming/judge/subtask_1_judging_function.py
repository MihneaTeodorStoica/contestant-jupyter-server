predicted = submission['output_values'].astype(float)
expected = submission['correct_values'].astype(float)
error = round(float((predicted - expected).abs().mean()), 4)
score = round(max(0.0, 100.0 - 20.0 * error), 2)

return score, error, score, error
