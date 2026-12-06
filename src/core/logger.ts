import * as vscode from 'vscode';

export class Logger {
  private channel = vscode.window.createOutputChannel('Python Tools');
  info(msg: string): void { this.channel.appendLine(`[${new Date().toISOString()}] ${msg}`); }
  error(msg: string, err?: unknown): void {
    const detail = err instanceof Error ? err.stack || err.message : err ? String(err) : '';
    this.channel.appendLine(`[${new Date().toISOString()}] ERROR ${msg}${detail ? '\n' + detail : ''}`);
  }
  show(): void { this.channel.show(true); }
  dispose(): void { this.channel.dispose(); }
}
