baseline = 0
best_score = 1

def score(metric):
  if metric < baseline:
    return 3
  if metric < best_score:
    return 10 + int((metric - baseline) * 90)
  return 100

partial, rest = model_selection.train_test_split(submission, test_size=0.3, random_state=0)

partial_metric = metrics.f1_score(partial['correct_values'], partial['output_values'], average="weighted", pos_label="true")
partial_score = score(partial_metric)

complete_metric = metrics.f1_score(submission['correct_values'], submission['output_values'], average="weighted", pos_label="true")
complete_score = score(complete_metric)

return partial_score, partial_metric, complete_score, complete_metric
