predicted = submission['output_values'].astype(float).astype(int)
expected = submission['correct_values'].astype(float).astype(int)
accuracy = round(float((predicted == expected).mean()), 4)
score = round(100 * accuracy, 2)

return score, accuracy, score, accuracy
