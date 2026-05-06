import axios, { AxiosInstance, AxiosError } from 'axios';
import FormData from 'form-data';
import { hashPassword } from '../helpers/hash';
import { sleep } from '../helpers/sleep';

export type FileCategory =
  | 'pre_judging_script'
  | 'test_data'
  | 'train_data'
  | 'ground_truth';

export interface CreatedTask {
  id: number;
  title: string;
}

export interface CreateTaskOptions {
  judgingFunction?: string;
  maximumScore?: number;
}

export interface SubmissionRecord {
  id: string;
  state: string;
  partialTaskScore: string;
  completeTaskScore?: string;
  partialSubtaskScores: number[];
  partialSubtaskMetricValues: number[];
  completeSubtaskScores?: number[];
  completeSubtaskMetricValues?: number[];
}

const TERMINAL_SCORING_STATES = new Set([
  'scored',
  'partially_scored',
  'failed',
  'rejected',
  'error',
]);

export class JudgeClient {
  private http: AxiosInstance;
  private accessToken: string | null = null;

  constructor(public readonly baseUrl: string) {
    this.http = axios.create({
      baseURL: baseUrl,
      timeout: 30_000,
      validateStatus: () => true,
    });
  }

  async login(username: string, plaintextPassword: string): Promise<void> {
    const body = new URLSearchParams({
      username,
      password: hashPassword(plaintextPassword),
    });
    const res = await this.http.post('/auth/login', body, {
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    });
    if (res.status !== 200 && res.status !== 201) {
      throw new Error(
        `Judge login failed (${res.status}): ${describe(res.data)}`,
      );
    }
    const token = res.data?.accessToken;
    if (!token) {
      throw new Error(`Judge login response missing accessToken: ${JSON.stringify(res.data)}`);
    }
    this.accessToken = token;
  }

  getAccessToken(): string {
    if (!this.accessToken) {
      throw new Error('JudgeClient: not logged in (call login() first)');
    }
    return this.accessToken;
  }

  private authHeader(): Record<string, string> {
    return { Authorization: `Bearer ${this.getAccessToken()}` };
  }

  async createTask(
    orgSlug: string,
    competitionSlug: string,
    title: string,
    options: CreateTaskOptions = {},
  ): Promise<CreatedTask> {
    const url = `/organization/${orgSlug}/competition/${competitionSlug}/createTask`;
    const body = {
      title,
      statement: `Auto-created by integration-tests at ${new Date().toISOString()}`,
      editorial: ' ',
      submissionLimit: 50,
      finalSubmissionLimit: 5,
      publishTestDataDuringCompetition: 'false',
      canSubmitLocallyDuringCompetition: 'false',
      taskType: 'hackathon',
      settings: { baseline: 0 },
      subtasks: [
        {
          metricName: 'accuracy',
          maximumScore: options.maximumScore ?? 100,
          judgingFunction: options.judgingFunction ?? 'return 0, 0, 0, 0',
        },
      ],
    };
    const res = await this.http.put(url, body, { headers: this.authHeader() });
    if (res.status !== 200 && res.status !== 201) {
      throw new Error(
        `createTask failed (${res.status}) on ${url}: ${describe(res.data)}`,
      );
    }
    const id = res.data?.taskID;
    if (typeof id !== 'number') {
      throw new Error(
        `createTask response missing numeric taskID: ${JSON.stringify(res.data)}`,
      );
    }
    return { id, title };
  }

  async setTaskFile(
    orgSlug: string,
    competitionSlug: string,
    taskId: number,
    category: FileCategory,
    filename: string,
    contents: Buffer,
  ): Promise<void> {
    const url =
      `/organization/${orgSlug}/competition/${competitionSlug}/task/${taskId}/file` +
      `?file_category=${encodeURIComponent(category)}`;
    const form = new FormData();
    form.append('file', contents, { filename });
    const res = await this.http.put(url, form, {
      headers: { ...form.getHeaders(), ...this.authHeader() },
      maxBodyLength: Infinity,
      maxContentLength: Infinity,
    });
    if (res.status >= 300) {
      throw new Error(
        `setTaskFile(${category}) failed (${res.status}): ${describe(res.data)}`,
      );
    }
  }

  async deleteTask(orgSlug: string, competitionSlug: string, taskId: number): Promise<void> {
    try {
      await this.http.delete(
        `/organization/${orgSlug}/competition/${competitionSlug}/task/${taskId}`,
        { headers: this.authHeader() },
      );
    } catch {
      // cleanup must not fail the test
    }
  }

async getSubmission(submissionId: string): Promise<SubmissionRecord> {
    const res = await this.http.get(
      `/submission/${submissionId}?scoring_mode=partial`,
      { headers: this.authHeader() },
    );
    if (res.status >= 300) {
      throw new Error(
        `getSubmission failed (${res.status}): ${describe(res.data)}`,
      );
    }
    return res.data;
  }

  async waitForScoring(
    submissionId: string,
    timeoutMs = 60_000,
    pollMs = 500,
  ): Promise<SubmissionRecord> {
    const deadline = Date.now() + timeoutMs;
    let last: SubmissionRecord | undefined;
    while (Date.now() < deadline) {
      last = await this.getSubmission(submissionId);
      if (TERMINAL_SCORING_STATES.has(last.state)) {
        return last;
      }
      await sleep(pollMs);
    }
    throw new Error(
      `Submission ${submissionId} did not reach a terminal state within ${timeoutMs}ms; ` +
        `last state=${last?.state ?? 'unknown'}`,
    );
  }

  static unwrap(err: unknown): string {
    if (err instanceof AxiosError && err.response) {
      return `HTTP ${err.response.status}: ${JSON.stringify(err.response.data)}`;
    }
    return err instanceof Error ? err.message : String(err);
  }
}

function describe(data: unknown): string {
  if (data == null) return '<empty body>';
  if (typeof data === 'string') return data;
  try {
    return JSON.stringify(data);
  } catch {
    return String(data);
  }
}
