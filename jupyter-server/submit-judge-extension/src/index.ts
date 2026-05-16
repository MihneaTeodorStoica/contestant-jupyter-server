/**
 * JupyterLab extension - Submit to Judge
 *
 * Allows users to submit code to the judging system
 */

import {
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';

import { INotebookTracker } from '@jupyterlab/notebook';
import { LabIcon } from '@jupyterlab/ui-components';
import { CommandToolbarButton, Dialog, showDialog } from '@jupyterlab/apputils';
import { IFileBrowserFactory } from '@jupyterlab/filebrowser';

import { cancelSubmission, fetchConfig, fetchTasks, submitToJudge } from './api';
import { SubmissionDialogWidget } from './dialog';

// SVG string for the Nitro logo icon
const submitIconSvg = `<svg viewBox="0 0 4000 4000" xmlns="http://www.w3.org/2000/svg">
    <g id="Layer2">
        <g transform="matrix(1.36863,0,0,1.36863,-980.322,-250.644)">
            <path d="M1982.81,1721.07C2040.12,1735.71 2088.16,1749.13 2130.28,1761.66C2252.56,1798.05 2324.46,1826.52 2429.92,1853.44C2477.76,1866.41 2558,1881.51 2635.19,1888.36C2685.74,1892.84 2734.89,1893.99 2772.55,1888.33C2816.39,1881.9 2854.38,1867.36 2885.43,1847.06C2921.91,1823.21 2948.89,1791.79 2964.53,1756.88C2978.54,1725.61 2981.99,1686.02 2971.55,1649.8C2961.7,1615.64 2939.63,1584.61 2902.7,1565.94C2941.69,1582.69 2965.99,1613.31 2978.25,1647.64C2991.78,1685.55 2990.39,1727.98 2977.54,1762.23C2962.98,1801.04 2935.85,1836.79 2898,1865.04C2865.54,1889.27 2825.13,1907.68 2777.79,1917.65C2738.38,1925.82 2686.47,1927.73 2632.89,1925.9C2552.56,1923.15 2468.64,1911.76 2418.38,1900.97C2298.05,1873.19 2220.59,1842.76 2064.59,1802.3C2040.73,1796.11 2015.03,1789.68 1987.04,1782.98C1982.69,1842.02 1960.62,1887.51 1930.24,1915.64C1885.55,1957.04 1822.2,1965.12 1759.53,1924.25C1743.67,1913.88 1730.42,1900.4 1720.18,1884.85C1710.23,1869.71 1703.07,1852.66 1699.13,1834.81C1683.18,1762.6 1708.68,1725.29 1747.07,1706.43C1790.78,1684.95 1861.83,1692.77 1915.71,1704.56C1901.38,1641.8 1871.95,1552.82 1863.17,1431.63C1858.3,1364.48 1859.21,1287.79 1872.16,1200.54C1887.22,1080.62 1885.15,990.293 1868.64,919.167C1853.01,851.864 1824.16,802.599 1785.62,761.598C1711.45,682.474 1627.39,657.29 1549.71,661.033C1472.07,664.774 1401.79,698.411 1352.27,734.196C1336.79,745.375 1322.77,755.911 1312.07,767.11C1280.5,797.446 1244.25,841.56 1223.59,890.215C1209.45,923.516 1202.2,957.815 1209.01,991.466C1194.04,958.252 1193.43,920.925 1200.71,883.232C1211.77,826.012 1242.26,770.671 1269.83,731.047C1281.44,715.805 1296.23,699.763 1314.6,684.92C1370.48,639.768 1455.79,603.239 1547.12,599.908C1639.76,596.528 1739.92,628.044 1826.44,724.083C1869.88,772.448 1901.96,830.02 1918.47,908.117C1934.49,983.914 1935.97,1079.73 1917.82,1206.67C1907.79,1290.12 1908.59,1363.22 1915.3,1427.03C1925.3,1522.06 1948.47,1596.29 1965.29,1653.79C1972.68,1679.05 1978.82,1701.42 1982.81,1721.07ZM1923.56,1768.26C1920,1767.46 1916.4,1766.66 1912.76,1765.85C1870.43,1756.19 1810.42,1743.87 1774.61,1761.86C1757.64,1770.38 1753.03,1789.02 1760.37,1821.02C1762.74,1831.36 1766.94,1841.22 1772.79,1849.95C1778.35,1858.27 1785.49,1865.52 1794.06,1871.03C1828.11,1893.01 1862.47,1891.15 1886.62,1868.66C1908.86,1847.96 1922.32,1812.94 1923.56,1768.26Z" fill="rgb(229,124,93)"/>
        </g>
        <g transform="matrix(3.09995,0,0,1.45037,-2443.42,-319.549)">
            <path d="M1006.91,995.125C1006.83,1013.21 1005.41,1028.24 1001.88,1042.75C998.13,1058.19 991.94,1069.25 986.005,1079.54C977.364,1089.33 969.055,1098.55 959.303,1102.53C950.553,1106.09 941.784,1105.25 930.926,1104.48L976.753,1048.2C983.46,1041.74 989.559,1032.54 995.396,1021.02C999.53,1012.86 1003.48,1006.01 1006.91,995.125Z" fill="rgb(229,124,93)"/>
        </g>
        <g transform="matrix(3.0256,0,0,1.77321,-2366.98,-665.302)">
            <path d="M926.108,1105.64C925.598,1104.72 925.621,1103.27 926.159,1102.4C926.698,1101.53 927.549,1101.57 928.059,1102.49C933.616,1109.55 939.208,1114.75 944.839,1119.65C950.727,1124.78 956.416,1128.71 962.064,1131.19L1005.35,1156.02C1005.88,1156.19 1006.24,1157.08 1006.14,1158C1006.04,1158.92 1005.52,1159.53 1004.98,1159.36C999.775,1159.58 994.325,1161.09 987.948,1161.63C984.201,1161.95 980.375,1161.92 976.327,1161.32C970.037,1160.38 963.564,1157.64 956.9,1153.93C950.922,1148.53 944.83,1142.05 939.28,1133.03C934.422,1125.13 930.177,1116.09 926.108,1105.64Z" fill="rgb(229,124,93)"/>
        </g>
        <g transform="matrix(1.39719,0,0,1.35215,-738.665,-389.218)">
            <path d="M1031.41,1327.32C1080.92,1340.11 1119.11,1360.81 1152.24,1388.37C1187.45,1417.68 1214.68,1454.52 1241.44,1497.53C1263.67,1536.47 1282.64,1588.26 1285.07,1665.19C1286.02,1695.13 1284.43,1728.86 1278.06,1767.16C1271.05,1809.19 1257.34,1856.36 1238.49,1910.26C1204.05,2007.29 1192.97,2106.36 1203.87,2199.02C1215.26,2295.86 1251.32,2385.55 1311.18,2457.74C1386.93,2549.95 1489.39,2632.22 1629.85,2682.49C1737.22,2720.91 1866.47,2740.84 2022.94,2732.09C2132.37,2727.06 2284.17,2715.88 2451.36,2637.26C2564.61,2584.02 2685.06,2500.38 2804.23,2366.87C2916.78,2243.47 2980.36,2114.89 3015.61,1980.72C3031.02,1922.07 3040.54,1862.52 3047.89,1801.75C3058.85,1711.12 3064.86,1619.02 3064.49,1522.71C3064.28,1520.21 3066.07,1517.99 3068.5,1517.76C3070.93,1517.54 3073.08,1519.39 3073.29,1521.9C3089.78,1618.61 3103.04,1712.13 3103.2,1805.26C3103.31,1870.25 3096.36,1934.22 3083.99,1997.43C3054.84,2146.41 2989.72,2289.82 2873.27,2430.85C2747.33,2580.09 2618.34,2674.94 2496.26,2736.05C2315.14,2826.72 2148.99,2842.74 2029.23,2850.77C1855.1,2860.73 1711.09,2838.55 1591.78,2795.23C1429.7,2736.37 1312.49,2639.16 1226.02,2531.65C1154.06,2441.33 1110.86,2330.4 1099.36,2210.95C1088.91,2102.35 1104.22,1986.76 1147.11,1874.34C1165.6,1826.51 1177.73,1784.21 1186.9,1747.07C1194.76,1715.22 1200.88,1687.5 1203.36,1662.3C1209.34,1601.41 1200.88,1558.45 1187.63,1525.21C1172.23,1481.97 1155.11,1444.21 1129.98,1411.07C1105.08,1378.25 1074.31,1350.52 1031.41,1327.32Z" fill="rgb(229,124,93)"/>
        </g>
    </g>
</svg>`;

const submitIcon = new LabIcon({
  name: 'submit-judge:submit',
  svgstr: submitIconSvg
});

// SVG string for the convert icon
const convertIconSvg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor">
  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z"/>
  <path d="M14 2v6h6"/>
  <path d="M12 18v-6m0 0l-2 2m2-2l2 2" stroke="white" stroke-width="1.5" fill="none"/>
</svg>`;

const convertIcon = new LabIcon({
  name: 'submit-judge:convert',
  svgstr: convertIconSvg
});

/**
 * Initialization data for the submit-judge-extension
 */
const plugin: JupyterFrontEndPlugin<void> = {
  id: 'submit-judge-extension:plugin',
  description: 'A minimal JupyterLab extension with a toolbar button',
  autoStart: true,
  requires: [INotebookTracker, IFileBrowserFactory],
  activate: (app: JupyterFrontEnd, notebookTracker: INotebookTracker, fileBrowserFactory: IFileBrowserFactory) => {
    console.log('JupyterLab extension submit-judge-extension is activated!');

    // Register the command
    app.commands.addCommand('submit-judge:submit', {
      label: 'Submit to Judge',
      caption: 'Submit your code to the judging system',
      icon: submitIcon,
      execute: async () => {
        try {
          // Fetch configuration
          console.log('Fetching judge configuration...');
          const config = await fetchConfig(app);

          if (!config.accessToken) {
            await showDialog({
              title: 'Authentication Required',
              body: 'Please log in to submit.',
              buttons: [Dialog.okButton()]
            });
            return;
          }

          // Fetch tasks
          console.log('Fetching tasks...');
          const tasks = await fetchTasks(
            config.proxyUrl,
            config.accessToken
          );

          if (tasks.length === 0) {
            await showDialog({
              title: 'No Tasks Available',
              body: 'There are no tasks available for submission.',
              buttons: [Dialog.okButton()]
            });
            return;
          }

          // Show dialog
          const dialogWidget = new SubmissionDialogWidget(tasks, fileBrowserFactory);
          const result = await showDialog({
            title: 'Submit to Judge',
            body: dialogWidget,
            buttons: [
              Dialog.cancelButton(),
              Dialog.okButton({ label: 'Submit' })
            ]
          });

          if (result.button.accept) {
            const formData = dialogWidget.getValue();

            // Validate required fields
            if (!formData.taskId || !formData.sourceCodePath || !formData.outputPath) {
              await showDialog({
                title: 'Validation Error',
                body: 'Please fill in all required fields.',
                buttons: [Dialog.okButton()]
              });
              return;
            }

            // Validate source code file extension
            if (!formData.sourceCodePath.toLowerCase().endsWith('.py')) {
              await showDialog({
                title: 'Validation Error',
                body: 'Source code file must be a Python file (.py)',
                buttons: [Dialog.okButton()]
              });
              return;
            }

            // Validate source code file size (max 35 KB)
            try {
              const sourceFileModel = await app.serviceManager.contents.get(formData.sourceCodePath, {
                type: 'file',
                content: false
              });

              const fileSizeKB = (sourceFileModel.size || 0) / 1e3;
              if (fileSizeKB > 35) {
                await showDialog({
                  title: 'Validation Error',
                  body: `Source code file is too large (${fileSizeKB.toFixed(1)} KB). Maximum allowed size is 35 KB.`,
                  buttons: [Dialog.okButton()]
                });
                return;
              }
            } catch (err: any) {
              await showDialog({
                title: 'Validation Error',
                body: `Could not access source code file: ${err.message || err}`,
                buttons: [Dialog.okButton()]
              });
              return;
            }

            // Validate output file size (max 1 GB)
            try {
              const outputFileModel = await app.serviceManager.contents.get(formData.outputPath, {
                type: 'file',
                content: false
              });

              const fileSizeBytes = outputFileModel.size || 0;
              if (fileSizeBytes > 1e9) {
                const fileSizeMB = fileSizeBytes / 1e6;
                await showDialog({
                  title: 'Validation Error',
                  body: `Output file is too large (${fileSizeMB.toFixed(1)} MB). Maximum allowed size is 1 GB.`,
                  buttons: [Dialog.okButton()]
                });
                return;
              }
            } catch (err: any) {
              await showDialog({
                title: 'Validation Error',
                body: `Could not access output file: ${err.message || err}`,
                buttons: [Dialog.okButton()]
              });
              return;
            }

            // Loading dialog with a single Cancel button. hasClose: false
            // disables ESC / backdrop dismissal, so the only way for the
            // dialog's launch promise to settle is the Cancel button.
            //
            // We listen to that promise rather than overriding Dialog.reject:
            // overriding meant our handler raced with the main catch (the
            // proxy returns 499 in <10ms, faster than our handler could
            // dismiss the loading dialog, and the success dialog got
            // swallowed). With the promise-listener pattern, JupyterLab
            // disposes the loading dialog itself when the button is clicked
            // before our handler runs — by the time we open the next dialog
            // the previous one is fully gone.
            let cancelled = false;
            let loadingDisposed = false;
            const loadingDialog = new Dialog({
              title: 'Submitting...',
              body: 'Your submission is being processed. Click Cancel to stop and reset the proxy.',
              buttons: [Dialog.cancelButton({ label: 'Cancel submission' })],
              hasClose: false
            });

            const disposeLoading = () => {
              if (loadingDisposed) return;
              loadingDisposed = true;
              loadingDialog.dispose();
            };

            const onUserCancel = () => {
              if (cancelled) return;
              cancelled = true;
              loadingDisposed = true; // JupyterLab disposes the dialog itself
              // Fire-and-forget: the visible UX is driven by the /submit POST
              // returning 499 from the catch below; the proxy cancel just
              // accelerates that.
              cancelSubmission(config.proxyUrl, config.accessToken).catch(e => {
                console.warn('[cancelSubmission] proxy call failed (best-effort):', e);
              });
            };

            // launch() resolves on accept-button, rejects on cancel-button /
            // dispose. The dialog only has a cancel button, so any settlement
            // means the user cancelled.
            loadingDialog.launch().then(onUserCancel, onUserCancel);

            try {
              // Submit with file paths (proxy will fetch files from configured Jupyter URL)
              console.log('Submitting to judge with file paths...');
              const response = await submitToJudge(
                config.proxyUrl,
                config.accessToken,
                formData.taskId,
                formData.sourceCodePath,
                formData.outputPath,
                formData.note
              );

              disposeLoading();

              if (cancelled) {
                await showDialog({
                  title: 'Submission cancelled',
                  body: 'The proxy was reset and is ready for your next submission.',
                  buttons: [Dialog.okButton()]
                });
                return;
              }

              // Build success message with optional prejudging script output
              let successMessage = `Submission successful! ${response.id ? 'ID: ' + response.id : ''}`;
              if (response.prejudgingScriptOutput) {
                successMessage += '\n\nPrejudging Script Output:\n\n' + response.prejudgingScriptOutput;
              }

              await showDialog({
                title: 'Success',
                body: successMessage,
                buttons: [Dialog.okButton()]
              });
            } catch (submitErr: any) {
              disposeLoading();
              // 499 = the proxy auto-cancelled this submission because a newer
              // submit took its place (or /cancel-submission was called from
              // elsewhere). Show the same "cancelled" dialog as the explicit
              // Cancel-button path instead of "Submission Failed".
              if (cancelled || submitErr?.status === 499) {
                await showDialog({
                  title: 'Submission cancelled',
                  body: 'The proxy was reset and is ready for your next submission.',
                  buttons: [Dialog.okButton()]
                });
                return;
              }
              throw submitErr;
            }
          }
        } catch (err: any) {
          console.error('Submission error:', err);

          // Build error message with optional prejudging script output
          let errorMessage = `Error: ${err.message || err}`;
          if (err.prejudgingScriptOutput) {
            errorMessage += '\n\nPrejudging Script Output:\n\n' + err.prejudgingScriptOutput;
          }

          await showDialog({
            title: 'Submission Failed',
            body: errorMessage,
            buttons: [Dialog.okButton()]
          });
        }
      }
    });

    console.log('Submit to Judge command registered');

    // Register the convert to Python command
    console.log('Registering Convert to Python command...');
    app.commands.addCommand('submit-judge:convert-to-py', {
      label: 'Convert to .py',
      caption: 'Convert current notebook to Python file',
      icon: convertIcon,
      isVisible: () => {
        // Only show for .ipynb files
        const current = notebookTracker.currentWidget;
        if (!current) {
          return false;
        }
        const path = current.context.path;
        return path.toLowerCase().endsWith('.ipynb');
      },
      execute: async () => {
        const current = notebookTracker.currentWidget;
        if (!current) {
          await showDialog({
            title: 'No Notebook Open',
            body: 'Please open a notebook file to convert.',
            buttons: [Dialog.okButton()]
          });
          return;
        }

        const notebookPath = current.context.path;

        // Check if it's a notebook file
        if (!notebookPath.toLowerCase().endsWith('.ipynb')) {
          await showDialog({
            title: 'Not a Notebook',
            body: 'This command only works with Jupyter notebook files (.ipynb).',
            buttons: [Dialog.okButton()]
          });
          return;
        }

        try {
          // Generate output path by replacing .ipynb with .py
          const outputPath = notebookPath.replace(/\.ipynb$/i, '.py');

          // Use JupyterLab's built-in export functionality
          // Get the notebook content
          const model = await app.serviceManager.contents.get(notebookPath, {
            type: 'notebook',
            content: true
          });

          if (!model || !model.content) {
            throw new Error('Failed to read notebook content');
          }

          // Convert notebook to Python script
          const notebook = model.content;
          let pythonCode = '';

          // Process each cell
          if (notebook.cells) {
            for (const cell of notebook.cells) {
              if (cell.cell_type === 'code') {
                // Add code cells directly
                pythonCode += cell.source;
                if (!pythonCode.endsWith('\n')) {
                  pythonCode += '\n';
                }
                pythonCode += '\n';
              } else if (cell.cell_type === 'markdown') {
                // Add markdown cells as comments
                const lines = (typeof cell.source === 'string' ? cell.source : cell.source.join('')).split('\n');
                for (const line of lines) {
                  pythonCode += '# ' + line + '\n';
                }
                pythonCode += '\n';
              }
            }
          }

          // Save the Python file
          await app.serviceManager.contents.save(outputPath, {
            type: 'file',
            format: 'text',
            content: pythonCode
          });

          await showDialog({
            title: 'Conversion Successful',
            body: `Notebook has been converted to: ${outputPath}`,
            buttons: [Dialog.okButton()]
          });

          console.log('Notebook converted to Python:', outputPath);
        } catch (err: any) {
          console.error('Conversion error:', err);
          await showDialog({
            title: 'Conversion Failed',
            body: `Error: ${err.message || err}`,
            buttons: [Dialog.okButton()]
          });
        }
      }
    });

    console.log('Convert to Python command registered');

    // Add buttons to notebook toolbar
    notebookTracker.widgetAdded.connect((_sender, panel) => {
      // Add submit button
      const submitButton = new CommandToolbarButton({
        commands: app.commands,
        id: 'submit-judge:submit'
      });
      panel.toolbar.insertAfter('cellType', 'submit-to-judge', submitButton);

      // Add convert button (only visible for .ipynb files)
      const convertButton = new CommandToolbarButton({
        commands: app.commands,
        id: 'submit-judge:convert-to-py'
      });
      panel.toolbar.insertAfter('submit-to-judge', 'convert-to-py', convertButton);

      // Update button visibility based on file type
      const updateConvertButtonVisibility = () => {
        const path = panel.context.path;
        const isNotebook = path.toLowerCase().endsWith('.ipynb');
        if (isNotebook) {
          convertButton.show();
        } else {
          convertButton.hide();
        }
      };

      // Initial visibility check
      updateConvertButtonVisibility();

      // Update visibility when path changes
      panel.context.pathChanged.connect(updateConvertButtonVisibility);

      console.log('Submit to Judge and Convert to Python buttons added to notebook toolbar');
    });
  }
};

export default plugin;
