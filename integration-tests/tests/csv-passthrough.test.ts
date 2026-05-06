import { loadConfig } from '../src/config';
import { runJourney } from '../src/journey';
import { sampleTasks } from '../src/helpers/sample-tasks';

describe('CSV passthrough journey', () => {
  it('uploads task files, runs the notebook, and submits successfully', async () => {
    const config = loadConfig();
    const result = await runJourney(config, {
      label: 'csv-passthrough',
      files: sampleTasks.csvPassthrough,
      // The notebook emits submission.csv from the test features.
      outputFilename: 'submission.csv',
      runNotebook: true,
    });

    expect(result.submissionStatus).toBeGreaterThanOrEqual(200);
    expect(result.submissionStatus).toBeLessThan(300);
  });
});
