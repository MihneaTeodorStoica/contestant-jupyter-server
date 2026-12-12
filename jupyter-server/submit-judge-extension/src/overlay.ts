/**
 * Wait screen that covers JupyterLab while the proxy runs a submission
 */

import { JupyterFrontEnd } from '@jupyterlab/application';

import { cancelSubmission, fetchConfig, fetchSubmissionRunning, IJudgeConfig } from './api';

export class SubmissionWaitOverlay {
  private static readonly POLL_INTERVAL_MS = 2000;

  private readonly app: JupyterFrontEnd;
  private readonly node: HTMLDivElement;
  private config: IJudgeConfig | null = null;
  private ownSubmitRuns = false;

  constructor(app: JupyterFrontEnd) {
    this.app = app;
    this.node = this.createNode();
    document.body.appendChild(this.node);
  }

  /**
   * Start to follow the proxy's submission state in this tab
   */
  start(): void {
    window.setInterval(() => {
      void this.refresh();
    }, SubmissionWaitOverlay.POLL_INTERVAL_MS);
    void this.refresh();
  }

  /**
   * Keep the wait screen up while this tab's own submit request runs, and return its result
   */
  async coverWhile<T>(submit: () => Promise<T>): Promise<T> {
    this.ownSubmitRuns = true;
    this.node.style.display = 'flex';
    try {
      return await submit();
    } finally {
      this.ownSubmitRuns = false;
      await this.refresh();
    }
  }

  private async refresh(): Promise<void> {
    try {
      const config = await this.loadConfig();
      const running = await fetchSubmissionRunning(config.proxyUrl);
      const visible = running || this.ownSubmitRuns;
      this.node.style.display = visible ? 'flex' : 'none';
    } catch (err) {
      console.warn('Could not read the submission status:', err);
    }
  }

  private async loadConfig(): Promise<IJudgeConfig> {
    if (this.config === null) {
      this.config = await fetchConfig(this.app);
    }
    return this.config;
  }

  private async cancel(): Promise<void> {
    try {
      const config = await this.loadConfig();
      await cancelSubmission(config.proxyUrl, config.accessToken);
    } catch (err) {
      console.warn('Could not cancel the submission:', err);
    }
    await this.refresh();
  }

  private createNode(): HTMLDivElement {
    const node = document.createElement('div');
    node.className = 'jp-SubmitWaitOverlay';
    node.style.display = 'none';
    node.style.position = 'fixed';
    node.style.inset = '0';
    node.style.zIndex = '20000';
    node.style.flexDirection = 'column';
    node.style.alignItems = 'center';
    node.style.justifyContent = 'center';
    node.style.gap = '16px';
    node.style.background = 'var(--jp-layout-color0)';
    node.style.color = 'var(--jp-ui-font-color1)';
    node.style.fontFamily = 'var(--jp-ui-font-family)';

    const title = document.createElement('h2');
    title.textContent = 'Your submission is being processed';
    node.appendChild(title);

    const text = document.createElement('p');
    text.textContent =
      'JupyterLab is blocked in every tab until the submission ends, because it uses the resources of this notebook.';
    node.appendChild(text);

    const cancelButton = document.createElement('button');
    cancelButton.className = 'jp-Dialog-button jp-mod-reject jp-mod-styled';
    cancelButton.textContent = 'Cancel submission';
    cancelButton.onclick = () => {
      void this.cancel();
    };
    node.appendChild(cancelButton);

    return node;
  }
}
