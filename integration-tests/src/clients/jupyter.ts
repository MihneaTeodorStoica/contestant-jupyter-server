import axios, { AxiosInstance } from 'axios';
import { randomUUID } from 'crypto';
import { promises as fs } from 'fs';
import * as path from 'path';
import WebSocket from 'ws';
import { sleep } from '../helpers/sleep';

interface JupyterMessageHeader {
  msg_id: string;
  session: string;
  username: string;
  date: string;
  msg_type: string;
  version: string;
}

interface JupyterMessage {
  header: JupyterMessageHeader;
  parent_header: Partial<JupyterMessageHeader>;
  metadata: Record<string, unknown>;
  content: Record<string, unknown>;
  buffers: unknown[];
  channel?: 'shell' | 'iopub' | 'stdin' | 'control';
}

interface NotebookCell {
  cell_type: string;
  source: string | string[];
}

interface Notebook {
  cells: NotebookCell[];
}

const TEXT_EXTENSIONS = new Set(['.csv', '.txt', '.py', '.json']);

export class JupyterClient {
  private readonly http: AxiosInstance;
  private cookies: Map<string, string> = new Map();
  private readonly sessionId = randomUUID();

  constructor(public readonly baseUrl: string) {
    this.http = axios.create({
      baseURL: baseUrl,
      timeout: 30_000,
      validateStatus: () => true,
      maxRedirects: 0,
    });
  }

  async login(username: string, plaintextPassword: string): Promise<void> {
    const body = new URLSearchParams({ username, password: plaintextPassword });
    const loginRes = await this.request('POST', '/login', {
      data: body,
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    });
    if (loginRes.status !== 200 && loginRes.status !== 302) {
      throw new Error(`Jupyter login failed (${loginRes.status}): ${JSON.stringify(loginRes.data)}`);
    }
    if (typeof loginRes.data === 'object' && loginRes.data && (loginRes.data as any).error) {
      throw new Error(`Jupyter login rejected: ${(loginRes.data as any).error}`);
    }

    // Tornado only sets the _xsrf cookie when a handler accesses
    // self.xsrf_token; /login and /api/me don't, but /lab does (it
    // renders xsrf_form_html). Without _xsrf, every subsequent
    // POST/PUT/DELETE returns 403 "_xsrf argument missing".
    const lab = await this.request('GET', '/lab');
    if (lab.status !== 200) {
      throw new Error(`Jupyter /lab fetch failed (${lab.status}); _xsrf not seeded`);
    }
    if (!this.cookies.has('_xsrf')) {
      throw new Error('Jupyter did not set _xsrf cookie after /lab');
    }

    const me = await this.request('GET', '/api/me');
    if (me.status !== 200) {
      throw new Error(`Jupyter /api/me sanity check failed (${me.status})`);
    }
  }

  cookieHeader(): string {
    return [...this.cookies.entries()].map(([k, v]) => `${k}=${v}`).join('; ');
  }

  async uploadFile(remotePath: string, localPath: string): Promise<void> {
    const buf = await fs.readFile(localPath);
    const ext = path.extname(remotePath).toLowerCase();

    if (ext === '.ipynb') {
      const nb = JSON.parse(buf.toString('utf8'));
      await this.putContents(remotePath, { type: 'notebook', format: 'json', content: nb });
    } else if (TEXT_EXTENSIONS.has(ext)) {
      await this.putContents(remotePath, { type: 'file', format: 'text', content: buf.toString('utf8') });
    } else {
      await this.putContents(remotePath, { type: 'file', format: 'base64', content: buf.toString('base64') });
    }
  }

  async readFileBytes(remotePath: string): Promise<Buffer> {
    const res = await this.request('GET', `/api/contents/${encodeURI(remotePath)}?content=1`);
    if (res.status !== 200) {
      throw new Error(`readFile(${remotePath}) failed: ${res.status} ${JSON.stringify(res.data)}`);
    }
    const { format, content } = res.data;
    if (format === 'base64') return Buffer.from(content, 'base64');
    if (format === 'text') return Buffer.from(content, 'utf8');
    if (format === 'json') return Buffer.from(JSON.stringify(content), 'utf8');
    throw new Error(`Unexpected contents format: ${format}`);
  }

  async deleteFile(remotePath: string): Promise<void> {
    await this.request('DELETE', `/api/contents/${encodeURI(remotePath)}`);
  }

  private async putContents(remotePath: string, body: object): Promise<void> {
    const res = await this.request(
      'PUT',
      `/api/contents/${encodeURI(remotePath)}`,
      { data: body, headers: { 'Content-Type': 'application/json' } },
    );
    if (res.status !== 200 && res.status !== 201) {
      throw new Error(
        `Upload to ${remotePath} failed (${res.status}): ${JSON.stringify(res.data)}`,
      );
    }
  }

  async runNotebook(notebookRemotePath: string): Promise<void> {
    const cells = await this.fetchNotebookCells(notebookRemotePath);
    const session = await this.startSession(notebookRemotePath);
    try {
      const ws = await this.openKernel(session.kernel.id);
      try {
        for (let i = 0; i < cells.length; i++) {
          const cell = cells[i];
          if (cell.cell_type !== 'code') continue;
          const code = Array.isArray(cell.source) ? cell.source.join('') : cell.source;
          if (!code.trim()) continue;
          await this.executeCell(ws, code, i);
        }
      } finally {
        ws.close();
        await sleep(50);
      }
    } finally {
      await this.deleteSession(session.id);
    }
  }

  private async fetchNotebookCells(remotePath: string): Promise<NotebookCell[]> {
    const res = await this.request('GET', `/api/contents/${encodeURI(remotePath)}?content=1`);
    if (res.status !== 200) {
      throw new Error(`Notebook fetch failed: ${res.status} ${JSON.stringify(res.data)}`);
    }
    const nb: Notebook = res.data.content;
    return nb.cells;
  }

  private async startSession(notebookPath: string): Promise<{ id: string; kernel: { id: string } }> {
    const res = await this.request('POST', '/api/sessions', {
      data: {
        path: notebookPath,
        type: 'notebook',
        name: notebookPath,
        kernel: { name: 'python3' },
      },
      headers: { 'Content-Type': 'application/json' },
    });
    if (res.status !== 200 && res.status !== 201) {
      throw new Error(`Failed to start kernel session (${res.status}): ${JSON.stringify(res.data)}`);
    }
    return res.data;
  }

  private async deleteSession(sessionId: string): Promise<void> {
    await this.request('DELETE', `/api/sessions/${sessionId}`);
  }

  private openKernel(kernelId: string): Promise<WebSocket> {
    return new Promise((resolve, reject) => {
      const wsUrl =
        this.baseUrl.replace(/^http/, 'ws') +
        `/api/kernels/${kernelId}/channels?session_id=${this.sessionId}`;

      const xsrf = this.cookies.get('_xsrf');
      if (!xsrf) {
        reject(new Error('No _xsrf cookie set; login() must be called first'));
        return;
      }
      const ws = new WebSocket(wsUrl, {
        headers: { Cookie: this.cookieHeader(), 'X-XSRFToken': xsrf },
      });

      const onError = (err: Error) => reject(err);
      ws.once('open', () => {
        ws.off('error', onError);
        resolve(ws);
      });
      ws.once('error', onError);
    });
  }

  private executeCell(ws: WebSocket, code: string, cellIndex: number): Promise<void> {
    const msgId = randomUUID();
    const msg: JupyterMessage = {
      header: {
        msg_id: msgId,
        session: this.sessionId,
        username: 'integration-tests',
        date: new Date().toISOString(),
        msg_type: 'execute_request',
        version: '5.3',
      },
      parent_header: {},
      metadata: {},
      content: {
        code,
        silent: false,
        store_history: true,
        user_expressions: {},
        allow_stdin: false,
        stop_on_error: true,
      },
      buffers: [],
      channel: 'shell',
    };

    return new Promise((resolve, reject) => {
      const onMessage = (raw: WebSocket.RawData) => {
        let parsed: JupyterMessage;
        try {
          parsed = JSON.parse(raw.toString('utf8'));
        } catch {
          return;
        }
        if (parsed.parent_header?.msg_id !== msgId) return;
        if (parsed.header.msg_type !== 'execute_reply') return;

        ws.off('message', onMessage);
        const status = (parsed.content as any).status;
        if (status === 'ok') {
          resolve();
          return;
        }
        const c = parsed.content as { traceback: string[]; ename: string; evalue: string };
        reject(new Error(`Cell ${cellIndex} (${status}): ${c.ename}: ${c.evalue}\n${c.traceback.join('\n')}`));
      };
      ws.on('message', onMessage);
      ws.send(JSON.stringify(msg), (err) => {
        if (err) {
          ws.off('message', onMessage);
          reject(err);
        }
      });
    });
  }

  private async request(
    method: 'GET' | 'POST' | 'PUT' | 'DELETE',
    url: string,
    opts: { data?: unknown; headers?: Record<string, string> } = {},
  ) {
    const xsrf = this.cookies.get('_xsrf');
    const headers: Record<string, string> = { ...(opts.headers ?? {}) };
    const cookie = this.cookieHeader();
    if (cookie) headers.Cookie = cookie;
    if (xsrf && method !== 'GET') headers['X-XSRFToken'] = xsrf;

    const res = await this.http.request({ method, url, data: opts.data, headers });
    this.absorbCookies(res.headers['set-cookie']);
    return res;
  }

  private absorbCookies(setCookie: string[] | string | undefined): void {
    if (!setCookie) return;
    const list = Array.isArray(setCookie) ? setCookie : [setCookie];
    for (const sc of list) {
      const [pair] = sc.split(';');
      const idx = pair.indexOf('=');
      if (idx <= 0) continue;
      const name = pair.slice(0, idx).trim();
      const value = pair.slice(idx + 1).trim();
      if (value === '' || value === '""') {
        this.cookies.delete(name);
      } else {
        this.cookies.set(name, value);
      }
    }
  }
}
