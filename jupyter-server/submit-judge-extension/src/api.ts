/**
 * API client for judge submission system
 */

import { JupyterFrontEnd } from '@jupyterlab/application';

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
  canSubmitLocallyDuringCompetition?: boolean;
}

/**
 * Parse error response from API
 */
function parseErrorResponse(response: Response, responseText: string): {
  message: string;
  prejudgingOutput: string;
} {
  try {
    const error = JSON.parse(responseText);
    const message = error.message || error.error || error.details ||
                    error.detail || error.msg || error.errorMessage ||
                    error.reason || responseText || `Submission failed: ${response.statusText}`;
    return {
      message,
      prejudgingOutput: error.prejudgingScriptOutput || ''
    };
  } catch {
    return {
      message: responseText || `Submission failed: ${response.statusText}`,
      prejudgingOutput: ''
    };
  }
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
    const responseText = await response.text();
    const parsed = parseErrorResponse(response, responseText);
    throw new Error(`Failed to fetch tasks: ${parsed.message}`);
  }

  return await response.json();
}

/**
 * Tell whether the proxy runs a submission now
 */
export async function fetchSubmissionRunning(proxyUrl: string): Promise<boolean> {
  const response = await fetch(`${proxyUrl}/submission-status`, {
    method: 'GET'
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch the submission status: ${response.statusText}`);
  }

  const submissionStatus = await response.json();
  return submissionStatus.running;
}

/**
 * Cancel any in-flight submission on the proxy. Idempotent — returns
 * successfully whether or not anything was running. Best-effort: the caller
 * should swallow errors and continue.
 */
export async function cancelSubmission(
  proxyUrl: string,
  accessToken: string
): Promise<void> {
  const url = `${proxyUrl}/cancel-submission`;
  console.log('[cancelSubmission] POST', url);
  await fetch(url, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${accessToken}`,
      'Content-Type': 'application/json'
    },
    credentials: 'include'
  });
}

/**
 * Submit to proxy server (which forwards to judge API)
 * Sends file paths instead of file data - proxy fetches files from Jupyter
 */
export async function submitToJudge(
  proxyUrl: string,
  accessToken: string,
  taskId: string,
  sourceCodePath: string,
  outputPath: string,
  note: string
): Promise<any> {
  const url = `${proxyUrl}/task/${taskId}/submit`;

  console.log('[submitToJudge] Submitting to URL:', url);
  console.log('[submitToJudge] Task ID:', taskId);
  console.log('[submitToJudge] Source code path:', sourceCodePath);
  console.log('[submitToJudge] Output path:', outputPath);
  console.log('[submitToJudge] Starting submission at', new Date().toISOString());

  // Send JSON payload with file paths - proxy will fetch files from configured Jupyter URL
  // Omit note field if empty
  const payloadData: any = {
    sourceCodePath,
    outputPath
  };

  if (note && note.trim()) {
    payloadData.note = note;
  }

  const payload = JSON.stringify(payloadData);

  console.log('[submitToJudge] Payload size:', payload.length, 'bytes');

  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${accessToken}`,
      'Content-Type': 'application/json'
    },
    body: payload,
    credentials: 'include' // Include cookies for Jupyter session
  });

  console.log('[submitToJudge] Response received at', new Date().toISOString());
  console.log('[submitToJudge] Response status:', response.status, response.statusText);

  if (!response.ok) {
    // Get raw response text for logging
    const responseText = await response.text();
    console.log('[submitToJudge] Error response body (raw):', responseText);

    // Parse error response
    const parsed = parseErrorResponse(response, responseText);
    console.log('[submitToJudge] Parsed error message:', parsed.message);

    const error: any = new Error(parsed.message);
    error.status = response.status;
    error.prejudgingScriptOutput = parsed.prejudgingOutput;
    throw error;
  }

  return await response.json();
}
