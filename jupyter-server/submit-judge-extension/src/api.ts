/**
 * API client for judge submission system
 */

import { JupyterFrontEnd } from '@jupyterlab/application';
import { Contents } from '@jupyterlab/services';

/**
 * Judge configuration from server
 */
export interface IJudgeConfig {
  proxyUrl: string;
  accessToken: string;
}

/**
 * Task from judge API
 */
export interface ITask {
  id: number;
  title: string;
}

/**
 * Fetch judge configuration from Jupyter server
 */
export async function fetchConfig(app: JupyterFrontEnd): Promise<IJudgeConfig> {
  const baseUrl = app.serviceManager.serverSettings.baseUrl;
  const response = await fetch(`${baseUrl}judge-config`, {
    method: 'GET',
    credentials: 'include'
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch configuration: ${response.statusText}`);
  }

  return await response.json();
}

/**
 * Fetch available tasks from proxy server
 */
export async function fetchTasks(
  proxyUrl: string,
  token: string
): Promise<ITask[]> {
  const url = `${proxyUrl}/tasks`;

  const response = await fetch(url, {
    method: 'GET',
    headers: {
      'Authorization': `Bearer ${token}`,
      'Content-Type': 'application/json'
    }
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch tasks: ${response.statusText}`);
  }

  return await response.json();
}

/**
 * Convert base64 string to Blob
 */
function base64ToBlob(base64: string): Blob {
  const byteCharacters = atob(base64);
  const byteNumbers = new Array(byteCharacters.length);

  for (let i = 0; i < byteCharacters.length; i++) {
    byteNumbers[i] = byteCharacters.charCodeAt(i);
  }

  const byteArray = new Uint8Array(byteNumbers);
  return new Blob([byteArray]);
}

/**
 * Read file contents as base64
 */
export async function readFileAsBase64(
  path: string,
  contentsManager: Contents.IManager
): Promise<string> {
  const model = await contentsManager.get(path, {
    type: 'file',
    format: 'base64',
    content: true
  });

  if (!model || !model.content) {
    throw new Error(`Failed to read file: ${path}`);
  }

  return model.content;
}

/**
 * Create multipart form data with files
 */
export async function createFormData(
  sourceCodePath: string,
  outputPath: string,
  note: string,
  contentsManager: Contents.IManager
): Promise<FormData> {
  // Read files as base64
  const sourceContent = await readFileAsBase64(sourceCodePath, contentsManager);
  const outputContent = await readFileAsBase64(outputPath, contentsManager);

  // Convert base64 to Blob
  const sourceBlob = base64ToBlob(sourceContent);
  const outputBlob = base64ToBlob(outputContent);

  // Extract filenames
  const sourceFilename = sourceCodePath.split('/').pop() || 'source';
  const outputFilename = outputPath.split('/').pop() || 'output';

  // Create FormData
  const formData = new FormData();
  formData.append('sourceCode', sourceBlob, sourceFilename);
  formData.append('output', outputBlob, outputFilename);

  // Only append note if it's not empty
  if (note) {
    formData.append('note', note);
  }

  return formData;
}

/**
 * Submit to proxy server (which forwards to judge API)
 */
export async function submitToJudge(
  proxyUrl: string,
  accessToken: string,
  taskId: string,
  formData: FormData
): Promise<any> {
  const url = `${proxyUrl}/task/${taskId}/submit`;

  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${accessToken}`
      // Don't set Content-Type - browser will set it with boundary for multipart
    },
    body: formData
  });

  if (!response.ok) {
    let errorMessage = `Submission failed: ${response.statusText}`;
    let prejudgingScriptOutput = '';
    try {
      const error = await response.json();
      errorMessage = error.message || error.error || error.details || errorMessage;
      prejudgingScriptOutput = error.prejudgingScriptOutput || '';
    } catch {
      // If response is not JSON, use default error message
    }
    const error: any = new Error(errorMessage);
    error.prejudgingScriptOutput = prejudgingScriptOutput;
    throw error;
  }

  return await response.json();
}
