import * as vscode from 'vscode';
import * as fs from 'fs';
import { Services } from '../core/types';
import { ToolRunner, RunEvent } from '../runner';
import { SECTIONS } from '../modules/sections';
import { buildHtml } from './html';
import { computeOverview } from '../overview';
import { openFile, resultToMarkdown } from '../core/util';

const ALLOWED_COMMANDS = new Set(['pythonTools.selectInterpreter', 'pythonTools.ai.manageKeys', 'pythonTools.ai.selectProvider']);

export class DashboardPanel {
  static current: DashboardPanel | undefined;
  private disposables: vscode.Disposable[] = [];
  private ready = false;
  private overviewBusy = false;

  static show(svc: Services, runner: ToolRunner, section?: string): DashboardPanel {
    if (DashboardPanel.current) {
      DashboardPanel.current.panel.reveal(vscode.ViewColumn.Active);
      if (section) { DashboardPanel.current.post({ type: 'navigate', section }); }
      return DashboardPanel.current;
    }
    const panel = vscode.window.createWebviewPanel('pythonTools.dashboard', 'Python Tools', vscode.ViewColumn.Active, {
      enableScripts: true, retainContextWhenHidden: true,
      localResourceRoots: [vscode.Uri.joinPath(svc.ext.extensionUri, 'media')],
    });
    panel.iconPath = vscode.Uri.joinPath(svc.ext.extensionUri, 'media', 'icon-64.png');
    DashboardPanel.current = new DashboardPanel(panel, svc, runner, section);
    return DashboardPanel.current;
  }

  private constructor(private panel: vscode.WebviewPanel, private svc: Services, private runner: ToolRunner, section?: string) {
    void this.render(section);
    this.disposables.push(
      panel.onDidDispose(() => this.dispose()),
      panel.webview.onDidReceiveMessage((m) => void this.onMessage(m)),
      runner.onEvent((e) => this.onRunEvent(e)),
      vscode.workspace.onDidChangeConfiguration((e) => {
        if (e.affectsConfiguration('pythonTools.theme')) { this.post({ type: 'theme', theme: this.theme() }); }
        if (e.affectsConfiguration('pythonTools.ai')) { void this.pushAi(); }
      })
    );
  }

  private theme(): string { return vscode.workspace.getConfiguration('pythonTools').get<string>('theme') || 'dark'; }

  private async render(section?: string): Promise<void> {
    const boot = {
      sections: SECTIONS,
      tools: this.runner.tools.map((t) => ({ id: t.id, section: t.section, title: t.title, description: t.description, ai: !!t.ai })),
      favorites: this.svc.state.favorites(),
      history: this.svc.state.history(),
      theme: this.theme(),
      overview: this.svc.state.getOverview() || null,
      scores: this.svc.state.scores(),
      ai: await this.svc.ai.status(),
      results: Array.from(this.runner.lastResults.values()),
      running: this.runner.tools.filter((t) => this.runner.isRunning(t.id)).map((t) => t.id),
      section: section || 'dashboard',
      hasWorkspace: !!this.svc.py.workspaceRoot(),
    };
    this.panel.webview.html = buildHtml(this.panel.webview, this.svc.ext.extensionUri, boot);
  }

  post(msg: unknown): void { void this.panel.webview.postMessage(msg); }

  async pushAi(): Promise<void> { this.post({ type: 'ai', ai: await this.svc.ai.status() }); }
  pushHistory(): void { this.post({ type: 'history', history: this.svc.state.history() }); }

  async refreshOverview(force = false): Promise<void> {
    if (this.overviewBusy) { return; }
    if (!force && this.svc.state.getOverview()) { return; }
    this.overviewBusy = true;
    this.post({ type: 'overviewBusy', busy: true });
    try {
      const o = await computeOverview(this.svc);
      this.post({ type: 'overview', overview: o, scores: this.svc.state.scores() });
    } finally { this.overviewBusy = false; this.post({ type: 'overviewBusy', busy: false }); }
  }

  private onRunEvent(e: RunEvent): void {
    if (e.type === 'start') { this.post({ type: 'running', id: e.id, running: true }); }
    else if (e.type === 'done') { this.post({ type: 'running', id: e.id, running: false }); }
    else if (e.type === 'result') { this.post({ type: 'result', payload: e.payload }); }
    else if (e.type === 'history') { this.post({ type: 'history', history: e.history }); }
  }

  private async onMessage(m: any): Promise<void> {
    try {
      switch (m && m.type) {
        case 'ready': this.ready = true; void this.refreshOverview(false); break;
        case 'run': if (typeof m.id === 'string') { void this.runner.run(m.id); } break;
        case 'refresh': await this.refreshOverview(true); break;
        case 'fav': this.post({ type: 'favorites', favorites: await this.svc.state.toggleFavorite(String(m.id)) }); break;
        case 'open': await openFile(this.svc.py.workspaceRoot(), String(m.file), typeof m.line === 'number' ? m.line : undefined); break;
        case 'copy': await vscode.env.clipboard.writeText(String(m.text || '')); vscode.window.setStatusBarMessage('Copied to clipboard', 2000); break;
        case 'setTheme': if (['auto', 'dark', 'light'].includes(m.theme)) { await vscode.workspace.getConfiguration('pythonTools').update('theme', m.theme, vscode.ConfigurationTarget.Global); } break;
        case 'clearHistory': await this.svc.state.clearHistory(); this.pushHistory(); break;
        case 'command': if (ALLOWED_COMMANDS.has(m.command)) { await vscode.commands.executeCommand(m.command); await this.pushAi(); } break;
        case 'export': await this.exportResult(String(m.id), m.format === 'json' ? 'json' : 'md'); break;
      }
    } catch (e) {
      this.svc.log.error('Webview message failed', e);
      vscode.window.showErrorMessage(`Python Tools: ${e instanceof Error ? e.message : String(e)}`);
    }
  }

  private async exportResult(id: string, format: 'md' | 'json'): Promise<void> {
    const r = this.runner.lastResults.get(id);
    if (!r) { return; }
    const root = this.svc.py.workspaceRoot();
    const name = id.replace(/[^\w.-]/g, '-') + '.' + format;
    const uri = await vscode.window.showSaveDialog({ defaultUri: root ? vscode.Uri.joinPath(vscode.Uri.file(root), name) : undefined, filters: format === 'md' ? { Markdown: ['md'] } : { JSON: ['json'] } });
    if (!uri) { return; }
    const body = format === 'md' ? resultToMarkdown(r) : JSON.stringify(r, null, 2);
    await fs.promises.writeFile(uri.fsPath, body, 'utf8');
    vscode.window.showInformationMessage(`Saved ${uri.fsPath}`);
  }

  private dispose(): void {
    DashboardPanel.current = undefined;
    this.disposables.forEach((d) => d.dispose());
    this.disposables = [];
    void this.ready;
  }
}
