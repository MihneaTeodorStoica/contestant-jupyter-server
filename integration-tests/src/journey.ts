import * as path from 'path';
import { JudgeClient, SubmissionRecord } from './clients/judge';
import { JupyterClient } from './clients/jupyter';
import { ProxyClient } from './clients/proxy';
import { Config } from './config';
import { TaskFiles, readBytes } from './helpers/sample-tasks';

export interface JourneyOverrides {
  judgingFunction?: string;
  preJudgingScriptPath?: string;
  testDataPath?: string;
  groundTruthPath?: string;
}

export interface JourneyOptions {
  label: string;
  files: TaskFiles;
  outputFilename: string;
  runNotebook: boolean;
  waitForScoring?: boolean;
  extraContestantFiles?: { remoteName: string; localPath: string }[];
  overrides?: JourneyOverrides;
}

export interface JourneyResult {
  taskId: number;
  submissionStatus: number;
  submissionBody: unknown;
  submissionId?: string;
  scoredSubmission?: SubmissionRecord;
}

export async function runJourney(
  config: Config,
  opts: JourneyOptions,
): Promise<JourneyResult> {
  const judge = new JudgeClient(config.judgeBaseUrl);
  const jupyter = new JupyterClient(config.jupyterBaseUrl);
  const proxy = new ProxyClient(config.proxyBaseUrl);

  await judge.login(config.username, config.password);
  const task = await judge.createTask(
    config.organizationSlug,
    config.competitionSlug,
    `[integration-tests] ${opts.label} ${Date.now()}`,
    { judgingFunction: opts.overrides?.judgingFunction },
  );

  try {
    const preJudgePath = opts.overrides?.preJudgingScriptPath ?? opts.files.judge.preJudgingScript;
    const testDataPath = opts.overrides?.testDataPath ?? opts.files.judge.testData;

    await judge.setTaskFile(
      config.organizationSlug,
      config.competitionSlug,
      task.id,
      'pre_judging_script',
      'pre_judging_script.py',
      await readBytes(preJudgePath),
    );
    await judge.setTaskFile(
      config.organizationSlug,
      config.competitionSlug,
      task.id,
      'test_data',
      path.basename(testDataPath),
      await readBytes(testDataPath),
    );

    if (opts.overrides?.groundTruthPath) {
      await judge.setTaskFile(
        config.organizationSlug,
        config.competitionSlug,
        task.id,
        'ground_truth',
        path.basename(opts.overrides.groundTruthPath),
        await readBytes(opts.overrides.groundTruthPath),
      );
    }

    await jupyter.login(config.username, config.password);

    const notebookRemote = path.basename(opts.files.contestant.notebook);
    await jupyter.uploadFile(notebookRemote, opts.files.contestant.notebook);
    await jupyter.uploadFile(
      path.basename(opts.files.contestant.trainData),
      opts.files.contestant.trainData,
    );
    if (opts.files.contestant.testData) {
      await jupyter.uploadFile(
        path.basename(opts.files.contestant.testData),
        opts.files.contestant.testData,
      );
    }
    for (const extra of opts.extraContestantFiles ?? []) {
      await jupyter.uploadFile(extra.remoteName, extra.localPath);
    }

    if (opts.runNotebook) {
      await jupyter.runNotebook(notebookRemote);
    }

    const produced = await jupyter.readFileBytes(opts.outputFilename);
    if (produced.length === 0) {
      throw new Error(`Output file ${opts.outputFilename} is empty`);
    }

    const result = await proxy.submit(
      {
        taskId: task.id,
        sourceCodePath: notebookRemote,
        outputPath: opts.outputFilename,
        note: `Integration test: ${opts.label}`,
      },
      jupyter.cookieHeader(),
      judge.getAccessToken(),
    );

    if (result.status >= 300) {
      process.stderr.write(
        `[journey] proxy submit ${result.status}: ${JSON.stringify(result.body)}\n`,
      );
    }

    const submissionId =
      typeof (result.body as any)?.submissionID === 'string'
        ? ((result.body as any).submissionID as string)
        : undefined;

    let scoredSubmission: SubmissionRecord | undefined;
    if (opts.waitForScoring && submissionId) {
      scoredSubmission = await judge.waitForScoring(submissionId);
    }

    return {
      taskId: task.id,
      submissionStatus: result.status,
      submissionBody: result.body,
      submissionId,
      scoredSubmission,
    };
  } finally {
    await judge.deleteTask(config.organizationSlug, config.competitionSlug, task.id);
  }
}
