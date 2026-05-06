import axios from 'axios';

export interface SubmitPayload {
  taskId: number;
  sourceCodePath: string;
  outputPath: string;
  note?: string;
}

export interface SubmitResult {
  status: number;
  body: unknown;
}

export class ProxyClient {
  constructor(public readonly baseUrl: string) {}

  async submit(
    payload: SubmitPayload,
    jupyterCookieHeader: string,
    judgeAccessToken: string,
  ): Promise<SubmitResult> {
    const url = `${this.baseUrl.replace(/\/$/, '')}/task/${payload.taskId}/submit`;
    const body: Record<string, string> = {
      sourceCodePath: payload.sourceCodePath,
      outputPath: payload.outputPath,
    };
    if (payload.note) body.note = payload.note;

    const res = await axios.post(url, body, {
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${judgeAccessToken}`,
        Cookie: jupyterCookieHeader,
      },
      timeout: 5 * 60_000,
      validateStatus: () => true,
      maxBodyLength: Infinity,
      maxContentLength: Infinity,
    });

    return { status: res.status, body: res.data };
  }
}
