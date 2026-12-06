import * as vscode from 'vscode';
import * as path from 'path';
import { Logger } from './core/logger';
import { PythonService } from './core/python';
import { StateService } from './core/state';
import { AiService } from './modules/ai';
import { Services, ToolContext } from './core/types';
import { buildTools } from './modules/registry';
import { selectInterpreter } from './modules/environments';
import { ToolRunner } from './runner';
import { DashboardPanel } from './ui/panel';
import { ToolsTree } from './ui/tree';

export function activate(context: vscode.ExtensionContext): void {
  const log = new Logger();
  const svc = {} as Services;
  svc.ext = context;
  svc.log = log;
  svc.py = new PythonService(context, log);
  svc.state = new StateService(context);
  svc.ai = new AiService(context, log);

  const tools = buildTools();
  const runner = new ToolRunner(svc, tools);
  const tree = new ToolsTree(tools);
  const ctxFor = (): ToolContext => ({ svc, root: svc.py.workspaceRoot(), token: new vscode.CancellationTokenSource().token });

  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  status.command = 'pythonTools.selectInterpreter';
  status.tooltip = 'Python Tools: click to select the interpreter';
  const updateStatus = async () => {
    const i = await svc.py.resolve();
    status.text = i ? `$(symbol-misc) Python ${i.version}` : '$(warning) No Python';
    status.show();
  };
  void updateStatus();

  const openDash = (section?: string) => DashboardPanel.show(svc, runner, section);

  context.subscriptions.push(
    log, status,
    vscode.window.registerTreeDataProvider('pythonTools.tools', tree),
    vscode.commands.registerCommand('pythonTools.openDashboard', () => openDash('dashboard')),
    vscode.commands.registerCommand('pythonTools.openSection', (id: string) => openDash(id)),
    vscode.commands.registerCommand('pythonTools.runTool', async (id: string) => {
      const t = runner.find(id);
      if (!t) { return; }
      openDash(t.section);
      await runner.run(id);
    }),
    vscode.commands.registerCommand('pythonTools.searchTools', async () => {
      const pick = await vscode.window.showQuickPick(tools.map((t) => ({ label: t.title, description: t.section, detail: t.description + (t.ai ? '  (optional AI)' : ''), id: t.id })), { title: 'Search Python Tools', matchOnDescription: true, matchOnDetail: true });
      if (pick) { await vscode.commands.executeCommand('pythonTools.runTool', pick.id); }
    }),
    vscode.commands.registerCommand('pythonTools.selectInterpreter', async () => {
      if (await selectInterpreter(ctxFor())) { await updateStatus(); await DashboardPanel.current?.refreshOverview(true); }
    }),
    vscode.commands.registerCommand('pythonTools.refresh', async (what?: string) => {
      if (what === 'ai') { await DashboardPanel.current?.pushAi(); return; }
      if (what === 'history') { DashboardPanel.current?.pushHistory(); return; }
      const p = openDash('dashboard');
      await p.refreshOverview(true);
    }),
    vscode.commands.registerCommand('pythonTools.clearHistory', async () => { await svc.state.clearHistory(); DashboardPanel.current?.pushHistory(); }),
    vscode.commands.registerCommand('pythonTools.ai.manageKeys', async () => { await svc.ai.manageKeys(); await DashboardPanel.current?.pushAi(); }),
    vscode.commands.registerCommand('pythonTools.ai.selectProvider', async () => { await svc.ai.selectProvider(); await DashboardPanel.current?.pushAi(); }),
    vscode.commands.registerCommand('pythonTools.ai.explainSelection', () => vscode.commands.executeCommand('pythonTools.runTool', 'ai.file')),
    vscode.commands.registerCommand('pythonTools.ai.detectBugs', () => vscode.commands.executeCommand('pythonTools.runTool', 'ai.bugs')),
    vscode.commands.registerCommand('pythonTools.ai.generateTests', () => vscode.commands.executeCommand('pythonTools.runTool', 'ai.tests')),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration('pythonTools.pythonPath') || e.affectsConfiguration('python.defaultInterpreterPath')) { svc.py.invalidate(); void updateStatus(); }
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => { svc.py.invalidate(); void updateStatus(); }),
  );
  void path;
  log.info('Python Tools activated');
}

export function deactivate(): void { /* nothing to clean up */ }
