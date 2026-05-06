import { loadConfig } from '../src/config';
import { runJourney } from '../src/journey';
import { sampleTasks } from '../src/helpers/sample-tasks';

describe('Simple model journey', () => {
  it('trains a regressor in Jupyter, cloudpickles it, and submits via the proxy', async () => {
    const config = loadConfig();
    const result = await runJourney(config, {
      label: 'simple-model',
      files: sampleTasks.simpleModel,
      // The notebook trains LinearRegression and cloudpickle.dumps to submission.pkl.
      outputFilename: 'submission.pkl',
      runNotebook: true,
    });

    expect(result.submissionStatus).toBeGreaterThanOrEqual(200);
    expect(result.submissionStatus).toBeLessThan(300);
  });
});
