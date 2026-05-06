import { loadConfig } from '../src/config';
import { runJourney } from '../src/journey';
import { sampleTasks } from '../src/helpers/sample-tasks';

describe('Interactive streaming journey', () => {
  it('builds a stateful exponential smoother, cloudpickles it, and submits', async () => {
    const config = loadConfig();
    const result = await runJourney(config, {
      label: 'interactive-streaming',
      files: sampleTasks.interactiveStreaming,
      outputFilename: 'submission.pkl',
      runNotebook: true,
    });

    expect(result.submissionStatus).toBeGreaterThanOrEqual(200);
    expect(result.submissionStatus).toBeLessThan(300);
  });
});
