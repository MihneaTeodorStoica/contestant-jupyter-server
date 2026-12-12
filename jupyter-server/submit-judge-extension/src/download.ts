import { JupyterFrontEnd } from '@jupyterlab/application';
import { CommandToolbarButton, Dialog, showDialog } from '@jupyterlab/apputils';
import { FileBrowser } from '@jupyterlab/filebrowser';
import { ServerConnection } from '@jupyterlab/services';
import { downloadIcon } from '@jupyterlab/ui-components';
import { Widget } from '@lumino/widgets';

import { fetchConfig, fetchTasks, ITask } from './api';

interface ITaskFilesDownload {
  taskID: string;
  folder: string;
  state: 'running' | 'done' | 'failed';
  bytesWritten: number;
  files: string[];
  error: string | null;
}

interface IExistingFiles {
  message: string;
  existing: string[];
}

const DOWNLOAD_COMMAND = 'submit-judge:download-task-files';
const EXTRACT_COMMAND = 'submit-judge:extract-zip';
const PROGRESS_POLL_INTERVAL_MS = 1000;
const LISTED_EXISTING_FILES = 5;

function requestJupyter(app: JupyterFrontEnd, path: string, init: RequestInit): Promise<Response> {
  const settings = app.serviceManager.serverSettings;
  const url = `${settings.baseUrl}${path}`;
  return ServerConnection.makeRequest(url, init, settings);
}

function postJSON(app: JupyterFrontEnd, path: string, body: object): Promise<Response> {
  const init = { method: 'POST', body: JSON.stringify(body) };
  return requestJupyter(app, path, init);
}

async function showMessage(title: string, body: string): Promise<void> {
  await showDialog({ title, body, buttons: [Dialog.okButton()] });
}

async function confirmOverwrite(conflict: IExistingFiles): Promise<boolean> {
  const listedFiles = conflict.existing.slice(0, LISTED_EXISTING_FILES);
  const hiddenCount = conflict.existing.length - listedFiles.length;
  let body = `${conflict.message}\n\n${listedFiles.join('\n')}`;
  if (hiddenCount > 0) {
    body += `\nand ${hiddenCount} more`;
  }
  const result = await showDialog({
    title: 'Replace the files?',
    body,
    buttons: [Dialog.cancelButton(), Dialog.warnButton({ label: 'Replace' })]
  });
  return result.button.accept;
}

async function postWithOverwriteConfirmation(
  app: JupyterFrontEnd,
  path: string,
  body: object
): Promise<Response | null> {
  const firstResponse = await postJSON(app, path, { ...body, overwrite: false });
  if (firstResponse.status !== 409) {
    return firstResponse;
  }
  const conflict: IExistingFiles = await firstResponse.json();
  if (conflict.existing.length === 0) {
    await showMessage('Not started', conflict.message);
    return null;
  }
  const overwrite = await confirmOverwrite(conflict);
  if (!overwrite) {
    return null;
  }
  return postJSON(app, path, { ...body, overwrite: true });
}

async function readErrorMessage(response: Response): Promise<string> {
  const responseText = await response.text();
  try {
    const error = JSON.parse(responseText);
    return error.message || responseText;
  } catch {
    return responseText || response.statusText;
  }
}

async function pickTask(tasks: ITask[]): Promise<string | null> {
  const select = document.createElement('select');
  select.className = 'jp-mod-styled';
  for (const task of tasks) {
    const option = document.createElement('option');
    option.value = task.id.toString();
    option.text = task.title;
    select.appendChild(option);
  }
  const body = new Widget({ node: select });
  const result = await showDialog({
    title: 'Download task files',
    body,
    buttons: [Dialog.cancelButton(), Dialog.okButton({ label: 'Download' })]
  });
  if (!result.button.accept) {
    return null;
  }
  return select.value;
}

function describeProgress(download: ITaskFilesDownload): string {
  const megabytes = (download.bytesWritten / 1e6).toFixed(1);
  return `${download.files.length} file(s) done, ${megabytes} MB written to ${download.folder}/`;
}

function waitForNextPoll(): Promise<void> {
  return new Promise(resolve => window.setTimeout(resolve, PROGRESS_POLL_INTERVAL_MS));
}

async function followDownload(app: JupyterFrontEnd, taskID: string): Promise<ITaskFilesDownload> {
  const progressText = new Widget();
  progressText.node.textContent = 'Starting...';
  const progressDialog = new Dialog({
    title: 'Downloading task files',
    body: progressText,
    buttons: [Dialog.okButton({ label: 'Hide' })],
    hasClose: false
  });
  void progressDialog.launch();

  try {
    for (;;) {
      const response = await requestJupyter(app, `task-files/${taskID}`, { method: 'GET' });
      const download: ITaskFilesDownload = await response.json();
      if (download.state !== 'running') {
        return download;
      }
      progressText.node.textContent = describeProgress(download);
      await waitForNextPoll();
    }
  } finally {
    progressDialog.dispose();
  }
}

async function showDownloadResult(download: ITaskFilesDownload): Promise<void> {
  if (download.state === 'failed') {
    await showMessage('Download failed', download.error || 'The download stopped.');
    return;
  }
  if (download.files.length === 0) {
    await showMessage('No files', 'This task has no files that you may download now.');
    return;
  }
  const fileList = download.files.join('\n');
  await showMessage('Download complete', `Saved to ${download.folder}/:\n\n${fileList}`);
}

async function downloadTaskFiles(app: JupyterFrontEnd, fileBrowser: FileBrowser): Promise<void> {
  const config = await fetchConfig(app);
  if (!config.accessToken) {
    await showMessage('Authentication Required', 'Please log in to download task files.');
    return;
  }
  const tasks = await fetchTasks(config.proxyUrl, config.accessToken);
  if (tasks.length === 0) {
    await showMessage('No Tasks Available', 'There are no tasks to download files for.');
    return;
  }
  const taskID = await pickTask(tasks);
  if (taskID === null) {
    return;
  }

  const startResponse = await postWithOverwriteConfirmation(app, `task-files/${taskID}`, {});
  if (startResponse === null) {
    return;
  }
  if (!startResponse.ok) {
    const message = await readErrorMessage(startResponse);
    await showMessage('Download failed', message);
    return;
  }

  const download = await followDownload(app, taskID);
  await fileBrowser.model.refresh();
  await showDownloadResult(download);
}

function findSelectedZipPath(fileBrowser: FileBrowser): string | null {
  const selectedItems = Array.from(fileBrowser.selectedItems());
  if (selectedItems.length !== 1) {
    return null;
  }
  const selectedItem = selectedItems[0];
  const isZip = selectedItem.name.toLowerCase().endsWith('.zip');
  return isZip ? selectedItem.path : null;
}

async function extractSelectedZip(app: JupyterFrontEnd, fileBrowser: FileBrowser): Promise<void> {
  const zipPath = findSelectedZipPath(fileBrowser);
  if (zipPath === null) {
    return;
  }
  const response = await postWithOverwriteConfirmation(app, 'extract', { path: zipPath });
  if (response === null) {
    return;
  }
  if (!response.ok) {
    const message = await readErrorMessage(response);
    await showMessage('Extraction failed', message);
    return;
  }
  await fileBrowser.model.refresh();
  const extraction = await response.json();
  await showMessage('Extraction complete', `Extracted ${extraction.extracted} entries next to the archive.`);
}

async function showFailure(title: string, action: () => Promise<void>): Promise<void> {
  try {
    await action();
  } catch (err: any) {
    console.error(title, err);
    await showMessage(title, `Error: ${err.message || err}`);
  }
}

export function addTaskFileCommands(app: JupyterFrontEnd, fileBrowser: FileBrowser): void {
  app.commands.addCommand(DOWNLOAD_COMMAND, {
    label: 'Download task files',
    caption: 'Download the files of a task into a folder here',
    icon: downloadIcon,
    execute: () => showFailure('Download failed', () => downloadTaskFiles(app, fileBrowser))
  });
  const downloadButton = new CommandToolbarButton({
    commands: app.commands,
    id: DOWNLOAD_COMMAND,
    label: 'Task files',
    caption: 'Download task files'
  });
  fileBrowser.toolbar.addItem('download-task-files', downloadButton);

  app.commands.addCommand(EXTRACT_COMMAND, {
    label: 'Extract here',
    caption: 'Extract this zip archive next to itself',
    isVisible: () => findSelectedZipPath(fileBrowser) !== null,
    execute: () => showFailure('Extraction failed', () => extractSelectedZip(app, fileBrowser))
  });
  app.contextMenu.addItem({
    command: EXTRACT_COMMAND,
    selector: '.jp-DirListing-item',
    rank: 3
  });
}
