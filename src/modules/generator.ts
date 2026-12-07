import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { ensureModule, tail } from '../core/util';
import { venvPython } from '../core/python';
import { toResult } from './factory';

const TEMPLATES: { id: string; title: string }[] = [
  { id: 'basic', title: 'Basic Python Project' }, { id: 'cli', title: 'CLI Application' }, { id: 'package', title: 'Python Package Starter' },
  { id: 'flask', title: 'Flask Starter' }, { id: 'fastapi', title: 'FastAPI / REST API Starter' }, { id: 'django', title: 'Django Starter' },
  { id: 'telegram', title: 'Telegram Bot' }, { id: 'discord', title: 'Discord Bot' }, { id: 'scraper', title: 'Web Scraper' },
  { id: 'desktop', title: 'Desktop Application (tkinter)' }, { id: 'datascience', title: 'Data Science Project' }, { id: 'automation', title: 'Automation Script' }, { id: 'ml', title: 'Machine Learning Starter' },
];

async function pick<T extends string>(title: string, items: { label: T; description?: string }[]): Promise<T | undefined> {
  const p = await vscode.window.showQuickPick(items, { title, ignoreFocusOut: true });
  return p ? (p.label as T) : undefined;
}

export async function createProject(c: ToolContext, templateId: string | undefined): Promise<ToolResult | undefined> {
  const meta = (await c.svc.py.helper(c, 'pt_generator.py', 'templates', [], { needsRoot: false })).templates as { id: string; desc: string }[];
  let id = templateId;
  if (!id) {
    const t = await vscode.window.showQuickPick(meta.map((m) => ({ label: TEMPLATES.find((x) => x.id === m.id)?.title || m.id, description: m.desc, id: m.id })), { title: 'Project template' });
    if (!t) { return undefined; }
    id = t.id;
  }
  const name = await vscode.window.showInputBox({ title: 'Project name', prompt: 'Letters, digits, - and _ (must start with a letter)', value: id === 'basic' ? 'my-project' : `my-${id}`, ignoreFocusOut: true, validateInput: (v) => (/^[A-Za-z][A-Za-z0-9_-]*$/.test(v) ? undefined : 'Start with a letter; use letters, digits, - or _') });
  if (!name) { return undefined; }
  const parent = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, canSelectMany: false, openLabel: 'Create project here', defaultUri: vscode.Uri.file(c.root ? path.dirname(c.root) : os.homedir()) });
  if (!parent) { return undefined; }
  const python = await vscode.window.showQuickPick(['3.9', '3.10', '3.11', '3.12', '3.13'].map((v) => ({ label: v, description: 'minimum Python version' })), { title: 'Minimum Python version' });
  if (!python) { return undefined; }
  const tests = await pick('Test framework', [{ label: 'pytest' }, { label: 'unittest', description: 'standard library, no install' }, { label: 'none' }]);
  if (!tests) { return undefined; }
  const formatter = await pick('Formatter / linter configuration', [{ label: 'ruff' }, { label: 'black' }, { label: 'none' }]);
  if (!formatter) { return undefined; }
  const manager = await pick('Dependency manager', [{ label: 'pip', description: 'requirements.txt + pyproject.toml' }, { label: 'poetry', description: 'pyproject.toml for Poetry' }, { label: 'uv', description: 'pyproject.toml, use "uv sync"' }]);
  if (!manager) { return undefined; }
  const git = await pick('Initialize a Git repository?', [{ label: 'yes' }, { label: 'no' }]);
  if (!git) { return undefined; }
  if (id === 'django' && !(await ensureModule(c, 'django', 'django'))) { return undefined; }
  const spec = { dir: parent[0].fsPath, name, template: id, python: python.label, tests, formatter, git: git === 'yes', manager };
  const tmp = path.join(os.tmpdir(), `pt-spec-${Date.now()}.json`);
  await fs.promises.writeFile(tmp, JSON.stringify(spec), 'utf8');
  let o;
  try { o = await c.svc.py.helper(c, 'pt_generator.py', 'create', ['--spec', tmp], { needsRoot: false }); }
  finally { await fs.promises.rm(tmp, { force: true }); }
  const res = toResult(o);
  const dir = String(o.path);
  res.after = async () => {
    if (manager === 'pip') {
      const venv = await vscode.window.showInformationMessage(`Create a virtual environment in ${name} and install its dependencies now?`, 'Create and install', 'Not now');
      if (venv === 'Create and install') {
        await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Creating environment...' }, async () => {
          const interp = await c.svc.py.require();
          const mk = await c.svc.py.run(['-m', 'venv', path.join(dir, '.venv')], { cwd: dir, timeoutMs: 300000 });
          if (mk.code !== 0) { vscode.window.showErrorMessage('Could not create the environment: ' + tail(mk.stderr || mk.error || '', 3)); return; }
          const req = fs.existsSync(path.join(dir, 'requirements-dev.txt')) ? 'requirements-dev.txt' : 'requirements.txt';
          const py = venvPython(path.join(dir, '.venv'));
          const inst = await c.svc.py.run(['-m', 'pip', 'install', '-r', req], { cwd: dir, timeoutMs: 900000, interp: { ...interp, cmd: py, baseArgs: [] } });
          if (inst.code === 0) { vscode.window.showInformationMessage('Environment ready in .venv'); }
          else { vscode.window.showErrorMessage('Dependency installation failed: ' + tail(inst.stderr || inst.error || '', 3)); }
        });
      }
    }
    const open = await vscode.window.showInformationMessage(`Project "${name}" created.`, 'Open in new window', 'Add to workspace', 'Done');
    if (open === 'Open in new window') { await vscode.commands.executeCommand('vscode.openFolder', vscode.Uri.file(dir), true); }
    else if (open === 'Add to workspace') { vscode.workspace.updateWorkspaceFolders(vscode.workspace.workspaceFolders?.length || 0, 0, { uri: vscode.Uri.file(dir) }); }
  };
  return res;
}

export const generatorTools: ToolDef[] = [
  { id: 'gen.new', section: 'generator', title: 'New Project', description: 'Pick a template and options (Python version, tests, formatter, Git, dependency manager).', run: (c) => createProject(c, undefined) },
  ...TEMPLATES.map((t): ToolDef => ({ id: `gen.${t.id}`, section: 'generator', title: t.title, description: `Create a new "${t.title}" project with README, config and optional tests.`, run: (c) => createProject(c, t.id) })),
];
