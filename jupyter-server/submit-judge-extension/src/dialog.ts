/**
 * Submission dialog widget
 */

import { Widget } from '@lumino/widgets';
import { ITask } from './api';
import { IFileBrowserFactory } from '@jupyterlab/filebrowser';

/**
 * Form data from submission dialog
 */
export interface ISubmissionFormData {
  taskId: string;
  sourceCodePath: string;
  outputPath: string;
  note: string;
}

/**
 * Submission dialog widget
 */
export class SubmissionDialogWidget extends Widget {
  private taskSelect: HTMLSelectElement;
  private sourceCodeInput: HTMLInputElement;
  private sourceCodeButton: HTMLButtonElement;
  private outputInput: HTMLInputElement;
  private outputButton: HTMLButtonElement;
  private noteTextarea: HTMLTextAreaElement;
  private fileBrowser: IFileBrowserFactory;

  constructor(tasks: ITask[], fileBrowser: IFileBrowserFactory) {
    super();
    this.addClass('jp-SubmitDialog');
    this.fileBrowser = fileBrowser;

    // Create form
    const form = document.createElement('div');
    form.className = 'jp-SubmitDialog-form';

    // Task selection
    const taskSection = this.createSection('Task *');
    this.taskSelect = document.createElement('select');
    this.taskSelect.className = 'jp-SubmitDialog-select';

    const defaultOption = document.createElement('option');
    defaultOption.value = '';
    defaultOption.text = 'Select a task...';
    this.taskSelect.appendChild(defaultOption);

    tasks.forEach(task => {
      const option = document.createElement('option');
      option.value = task.id.toString();
      option.text = task.title;
      this.taskSelect.appendChild(option);
    });

    taskSection.appendChild(this.taskSelect);

    const directSubmitHint = document.createElement('p');
    directSubmitHint.className = 'jp-SubmitDialog-note';
    directSubmitHint.textContent =
      'This task also takes submissions on Nitro Judge directly. A submission there keeps your kernels.';
    directSubmitHint.hidden = true;
    taskSection.appendChild(directSubmitHint);
    this.taskSelect.onchange = () => {
      const selectedTask = tasks.find(task => task.id.toString() === this.taskSelect.value);
      directSubmitHint.hidden = !selectedTask?.canSubmitLocallyDuringCompetition;
    };
    form.appendChild(taskSection);

    const kernelWarning = document.createElement('p');
    kernelWarning.className = 'jp-SubmitDialog-note';
    kernelWarning.textContent =
      'When the task checks submissions on this machine, a submit shuts down all your kernels: running cells stop, and every variable is lost.';
    form.appendChild(kernelWarning);

    // Source code file
    const sourceSection = this.createSection('Source Code File *');
    const sourceContainer = this.createFileInputWithButton('e.g., submissions/source.py');
    this.sourceCodeInput = sourceContainer.input;
    this.sourceCodeButton = sourceContainer.button;
    this.sourceCodeButton.onclick = async (event: Event) => {
      event.preventDefault();
      event.stopPropagation();
      await this.browseFile(this.sourceCodeInput, ['.py']);
    };
    sourceSection.appendChild(sourceContainer.container);
    form.appendChild(sourceSection);

    // Output file
    const outputSection = this.createSection('Output File *');
    const outputContainer = this.createFileInputWithButton('e.g., submissions/output.csv');
    this.outputInput = outputContainer.input;
    this.outputButton = outputContainer.button;
    this.outputButton.onclick = async (event: Event) => {
      event.preventDefault();
      event.stopPropagation();
      await this.browseFile(this.outputInput);
    };
    outputSection.appendChild(outputContainer.container);
    form.appendChild(outputSection);

    // Note
    const noteSection = this.createSection('Note (optional)');
    this.noteTextarea = document.createElement('textarea');
    this.noteTextarea.className = 'jp-SubmitDialog-textarea';
    this.noteTextarea.rows = 4;
    this.noteTextarea.placeholder = 'Enter submission notes...';
    noteSection.appendChild(this.noteTextarea);
    form.appendChild(noteSection);

    // Add styles
    const style = document.createElement('style');
    style.textContent = `
      .jp-SubmitDialog-form {
        padding: 10px;
      }
      .jp-SubmitDialog-section {
        margin-bottom: 20px;
      }
      .jp-SubmitDialog-label {
        display: block;
        font-weight: 500;
        margin-bottom: 8px;
        color: var(--jp-ui-font-color1);
      }
      .jp-SubmitDialog-note {
        margin: 8px 0 20px;
        max-width: 420px;
        color: var(--jp-ui-font-color2);
      }
      .jp-SubmitDialog-select,
      .jp-SubmitDialog-input,
      .jp-SubmitDialog-textarea {
        width: 100%;
        padding: 8px;
        border: 1px solid var(--jp-border-color1);
        border-radius: 4px;
        font-family: var(--jp-ui-font-family);
        font-size: var(--jp-ui-font-size1);
        background: var(--jp-layout-color1);
        color: var(--jp-ui-font-color1);
      }
      .jp-SubmitDialog-select:focus,
      .jp-SubmitDialog-input:focus,
      .jp-SubmitDialog-textarea:focus {
        outline: none;
        border-color: var(--jp-brand-color1);
      }
      .jp-SubmitDialog-textarea {
        resize: vertical;
      }
      .jp-SubmitDialog-fileInputContainer {
        display: flex;
        gap: 8px;
      }
      .jp-SubmitDialog-fileInputContainer .jp-SubmitDialog-input {
        flex: 1;
      }
      .jp-SubmitDialog-browseButton {
        padding: 8px 16px;
        border: 1px solid var(--jp-border-color1);
        border-radius: 4px;
        background: var(--jp-layout-color2);
        color: var(--jp-ui-font-color1);
        font-family: var(--jp-ui-font-family);
        font-size: var(--jp-ui-font-size1);
        cursor: pointer;
        white-space: nowrap;
      }
      .jp-SubmitDialog-browseButton:hover {
        background: var(--jp-layout-color3);
      }
    `;

    this.node.appendChild(style);
    this.node.appendChild(form);
  }

  /**
   * Create a section with label
   */
  private createSection(label: string): HTMLDivElement {
    const section = document.createElement('div');
    section.className = 'jp-SubmitDialog-section';

    const labelElement = document.createElement('label');
    labelElement.textContent = label;
    labelElement.className = 'jp-SubmitDialog-label';
    section.appendChild(labelElement);

    return section;
  }

  /**
   * Create a file input field with browse button
   */
  private createFileInputWithButton(placeholder: string): {
    container: HTMLDivElement,
    input: HTMLInputElement,
    button: HTMLButtonElement
  } {
    const container = document.createElement('div');
    container.className = 'jp-SubmitDialog-fileInputContainer';

    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'jp-SubmitDialog-input';
    input.placeholder = placeholder;

    const button = document.createElement('button');
    button.className = 'jp-SubmitDialog-browseButton';
    button.textContent = 'Browse...';
    button.type = 'button';

    container.appendChild(input);
    container.appendChild(button);

    return { container, input, button };
  }

  /**
   * Open file browser to select a file
   */
  private async browseFile(targetInput: HTMLInputElement, allowedExtensions?: string[]): Promise<void> {
    try {
      console.log('Opening file browser...');

      // Get the document manager from the tracker's current widget
      const tracker = this.fileBrowser.tracker;
      const widget = tracker.currentWidget;

      if (!widget) {
        console.error('No file browser widget available');
        alert('Unable to open file browser. Please ensure a file browser panel is open.');
        return;
      }

      const manager = widget.model.manager;

      // Create a simple inline file browser
      const pickerDiv = document.createElement('div');
      pickerDiv.style.position = 'fixed';
      pickerDiv.style.top = '50%';
      pickerDiv.style.left = '50%';
      pickerDiv.style.transform = 'translate(-50%, -50%)';
      pickerDiv.style.backgroundColor = 'var(--jp-layout-color1)';
      pickerDiv.style.border = '1px solid var(--jp-border-color1)';
      pickerDiv.style.borderRadius = '4px';
      pickerDiv.style.padding = '20px';
      pickerDiv.style.zIndex = '10001';
      pickerDiv.style.maxWidth = '600px';
      pickerDiv.style.maxHeight = '80vh';
      pickerDiv.style.overflow = 'auto';
      pickerDiv.style.boxShadow = '0 4px 6px rgba(0, 0, 0, 0.3)';

      const title = document.createElement('h3');
      if (allowedExtensions && allowedExtensions.length > 0) {
        title.textContent = `Select a file (${allowedExtensions.join(', ')})`;
      } else {
        title.textContent = 'Select a file';
      }
      title.style.marginTop = '0';
      title.style.color = 'var(--jp-ui-font-color1)';
      pickerDiv.appendChild(title);

      const fileList = document.createElement('div');
      fileList.style.marginBottom = '15px';
      pickerDiv.appendChild(fileList);

      let selectedFile = '';

      const loadDirectory = async (path: string) => {
        fileList.innerHTML = '<div style="color: var(--jp-ui-font-color2)">Loading...</div>';

        try {
          const contents = await manager.services.contents.get(path || '', { content: true });
          fileList.innerHTML = '';

          // Add parent directory link if not at root
          if (path) {
            const parentItem = document.createElement('div');
            parentItem.textContent = '📁 ..';
            parentItem.style.padding = '8px';
            parentItem.style.cursor = 'pointer';
            parentItem.style.color = 'var(--jp-ui-font-color1)';
            parentItem.onclick = () => {
              const parentPath = path.split('/').slice(0, -1).join('/');
              loadDirectory(parentPath);
            };
            parentItem.onmouseover = () => {
              parentItem.style.backgroundColor = 'var(--jp-layout-color2)';
            };
            parentItem.onmouseout = () => {
              parentItem.style.backgroundColor = '';
            };
            fileList.appendChild(parentItem);
          }

          if (contents.content) {
            for (const item of contents.content) {
              // Filter files by allowed extensions if specified
              if (item.type === 'file' && allowedExtensions && allowedExtensions.length > 0) {
                const hasAllowedExtension = allowedExtensions.some(ext =>
                  item.name.toLowerCase().endsWith(ext.toLowerCase())
                );
                if (!hasAllowedExtension) {
                  continue; // Skip files that don't match the allowed extensions
                }
              }

              const itemDiv = document.createElement('div');
              itemDiv.style.padding = '8px';
              itemDiv.style.cursor = 'pointer';
              itemDiv.style.color = 'var(--jp-ui-font-color1)';

              if (item.type === 'directory') {
                itemDiv.textContent = `📁 ${item.name}`;
                itemDiv.onclick = () => {
                  loadDirectory(item.path);
                };
              } else {
                itemDiv.textContent = `📄 ${item.name}`;
                itemDiv.onclick = () => {
                  selectedFile = item.path;
                  // Highlight selected
                  Array.from(fileList.children).forEach(child => {
                    (child as HTMLElement).style.backgroundColor = '';
                  });
                  itemDiv.style.backgroundColor = 'var(--jp-brand-color1)';
                };
              }

              itemDiv.onmouseover = () => {
                if (selectedFile !== item.path) {
                  itemDiv.style.backgroundColor = 'var(--jp-layout-color2)';
                }
              };
              itemDiv.onmouseout = () => {
                if (selectedFile !== item.path) {
                  itemDiv.style.backgroundColor = '';
                }
              };

              fileList.appendChild(itemDiv);
            }
          }
        } catch (error) {
          fileList.innerHTML = `<div style="color: var(--jp-error-color0)">Error loading directory: ${error}</div>`;
        }
      };

      // Buttons
      const buttonDiv = document.createElement('div');
      buttonDiv.style.display = 'flex';
      buttonDiv.style.gap = '10px';
      buttonDiv.style.justifyContent = 'flex-end';

      const cancelBtn = document.createElement('button');
      cancelBtn.textContent = 'Cancel';
      cancelBtn.style.padding = '8px 16px';
      cancelBtn.style.cursor = 'pointer';
      cancelBtn.onclick = () => {
        document.body.removeChild(pickerDiv);
      };

      const selectBtn = document.createElement('button');
      selectBtn.textContent = 'Select';
      selectBtn.style.padding = '8px 16px';
      selectBtn.style.cursor = 'pointer';
      selectBtn.onclick = () => {
        if (selectedFile) {
          // Validate file extension if filter is active
          if (allowedExtensions && allowedExtensions.length > 0) {
            const hasAllowedExtension = allowedExtensions.some(ext =>
              selectedFile.toLowerCase().endsWith(ext.toLowerCase())
            );
            if (!hasAllowedExtension) {
              alert(`Please select a file with one of these extensions: ${allowedExtensions.join(', ')}`);
              return;
            }
          }
          targetInput.value = selectedFile;
          console.log('Selected file:', selectedFile);
        }
        document.body.removeChild(pickerDiv);
      };

      buttonDiv.appendChild(cancelBtn);
      buttonDiv.appendChild(selectBtn);
      pickerDiv.appendChild(buttonDiv);

      document.body.appendChild(pickerDiv);
      await loadDirectory('');

    } catch (error) {
      console.error('Error opening file browser:', error);
      alert(`Error opening file browser: ${error}`);
    }
  }

  /**
   * Get form values
   */
  getValue(): ISubmissionFormData {
    return {
      taskId: this.taskSelect.value,
      sourceCodePath: this.sourceCodeInput.value.trim(),
      outputPath: this.outputInput.value.trim(),
      note: this.noteTextarea.value.trim()
    };
  }
}
