import { promises as fs } from 'fs';
import * as path from 'path';

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');
const SAMPLE_TASKS_DIR = path.join(REPO_ROOT, 'sample_tasks');

export type TaskFiles = {
  judge: {
    preJudgingScript: string;
    testData: string;
  };
  contestant: {
    notebook: string;
    trainData: string;
    testData?: string;
  };
};

export const sampleTasks = {
  csvPassthrough: {
    judge: {
      preJudgingScript: path.join(SAMPLE_TASKS_DIR, 'csv_passthrough/judge/pre_judging_script.py'),
      testData:         path.join(SAMPLE_TASKS_DIR, 'csv_passthrough/judge/test_data.csv'),
    },
    contestant: {
      notebook:  path.join(SAMPLE_TASKS_DIR, 'csv_passthrough/contestant_notebook/UserScript.ipynb'),
      trainData: path.join(SAMPLE_TASKS_DIR, 'csv_passthrough/contestant_notebook/train_data.csv'),
      testData:  path.join(SAMPLE_TASKS_DIR, 'csv_passthrough/contestant_notebook/test_data.csv'),
    },
  },
  simpleModel: {
    judge: {
      preJudgingScript: path.join(SAMPLE_TASKS_DIR, 'simple_model/judge/pre_judging_script.py'),
      testData:         path.join(SAMPLE_TASKS_DIR, 'simple_model/judge/test_data.csv'),
    },
    contestant: {
      notebook:  path.join(SAMPLE_TASKS_DIR, 'simple_model/contestant_notebook/UserScript.ipynb'),
      trainData: path.join(SAMPLE_TASKS_DIR, 'simple_model/contestant_notebook/train_data.csv'),
    },
  },
  interactiveStreaming: {
    judge: {
      preJudgingScript: path.join(SAMPLE_TASKS_DIR, 'interactive_streaming/judge/pre_judging_script.py'),
      testData:         path.join(SAMPLE_TASKS_DIR, 'interactive_streaming/judge/test_data.csv'),
    },
    contestant: {
      notebook:  path.join(SAMPLE_TASKS_DIR, 'interactive_streaming/contestant_notebook/UserScript.ipynb'),
      trainData: path.join(SAMPLE_TASKS_DIR, 'interactive_streaming/contestant_notebook/train_data.csv'),
    },
  },
} as const satisfies Record<string, TaskFiles>;

export const readBytes = (filePath: string): Promise<Buffer> => fs.readFile(filePath);
