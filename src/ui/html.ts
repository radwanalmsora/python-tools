import * as vscode from 'vscode';
import * as crypto from 'crypto';

export function buildHtml(webview: vscode.Webview, extUri: vscode.Uri, boot: unknown): string {
  const nonce = crypto.randomBytes(16).toString('hex');
  const uri = (...p: string[]) => webview.asWebviewUri(vscode.Uri.joinPath(extUri, 'media', ...p));
  const data = JSON.stringify(boot).replace(/</g, '\\u003c').replace(/\u2028|\u2029/g, '');
  const csp = [
    "default-src 'none'",
    `style-src ${webview.cspSource} 'nonce-${nonce}'`,
    `script-src 'nonce-${nonce}'`,
    `img-src ${webview.cspSource} data:`,
    `font-src ${webview.cspSource}`,
  ].join('; ');
  return `<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Python Tools</title>
<link rel="stylesheet" href="${uri('webview', 'main.css')}">
</head>
<body>
<div id="app" aria-live="polite"></div>
<script id="boot" type="application/json" nonce="${nonce}">${data}</script>
<script nonce="${nonce}" src="${uri('webview', 'main.js')}"></script>
</body>
</html>`;
}
