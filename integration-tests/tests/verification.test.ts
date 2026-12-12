import * as path from 'path';
import { loadConfig } from '../src/config';
import { runJourney } from '../src/journey';
import { sampleTasks } from '../src/helpers/sample-tasks';

const VERIFICATION_DIR = path.resolve(__dirname, '..', 'fixtures', 'verification');

const EXPECTED_SCORE = 42;

const VERIFICATION_JUDGING_FUNCTION = `
score = float(submission['output_values'].iloc[0])
return score, score, score, score
`.trim();

describe('Score-validation journey', () => {
  it('forwards a deterministic prejudging output through to the judge', async () => {
    const config = loadConfig();

    const result = await runJourney(config, {
      label: 'verification',
      files: sampleTasks.csvPassthrough,
      outputFilename: 'submission.csv',
      runNotebook: true,
      waitForScoring: true,
      overrides: {
        preJudgingScriptPath: path.join(VERIFICATION_DIR, 'pre_judging_script.py'),
        testDataPath:         path.join(VERIFICATION_DIR, 'test_data.csv'),
        groundTruthPath:      path.join(VERIFICATION_DIR, 'ground_truth.csv'),
        judgingFunction:      VERIFICATION_JUDGING_FUNCTION,
      },
    });

    expect(result.submissionStatus).toBeGreaterThanOrEqual(200);
    expect(result.submissionStatus).toBeLessThan(300);
    expect(result.submissionId).toBeDefined();
    expect(result.scoredSubmission?.state).toBe('success');
    expect(result.scoredSubmission?.partialSubtaskScores).toEqual([EXPECTED_SCORE]);
  });
});
