import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice, Block } from '../core/types';
import { exec, venvPython, Interp } from '../core/python';
import { tail } from '../core/util';

const IS_WIN = process.platform === 'win32';

export interface Found { path: string; version: string; source: string }

async function realOrSame(p: string): Promise<string> {
  try { return await fs.promises.realpath(p); } catch { return p; }
}

function globVersions(dir: string, re: RegExp, sub: string[]): string[] {
  try { return fs.readdirSync(dir).filter((d) => re.test(d)).map((d) => path.join(dir, d, ...sub)); } catch { return []; }
}

export async function detectInterpreters(): Promise<Found[]> {
  const cands: { p: string; source: string }[] = [];
  const names = IS_WIN ? ['python', 'python3'] : ['python3', 'python', ...[8, 9, 10, 11, 12, 13, 14].map((v) => `python3.${v}`)];
  const resolved: { p: string; source: string }[] = [];
  await Promise.all(names.map(async (n) => {
    const r = await exec(n, ['-c', 'import sys;print(sys.executable)'], { timeoutMs: 6000 });
    const p = r.stdout.trim().split(/\r?\n/).pop();
    if (r.code === 0 && p) { resolved.push({ p, source: 'PATH' }); }
  }));
  cands.push(...resolved);
  if (IS_WIN) {
    const r = await exec('py', ['-0p'], { timeoutMs: 6000 });
    for (const m of (r.stdout + r.stderr).matchAll(/([A-Za-z]:\\[^\r\n]*?python[w]?\.exe)/gi)) { cands.push({ p: m[1].trim(), source: 'Python Launcher' }); }
    const local = process.env.LOCALAPPDATA;
    if (local) { globVersions(path.join(local, 'Programs', 'Python'), /^Python3/i, ['python.exe']).forEach((p) => cands.push({ p, source: 'User install' })); }
    globVersions('C:\\', /^Python3/i, ['python.exe']).forEach((p) => cands.push({ p, source: 'C:\\' }));
    const pf = process.env.ProgramFiles;
    if (pf) { globVersions(pf, /^Python3/i, ['python.exe']).forEach((p) => cands.push({ p, source: 'Program Files' })); }
  } else {
    for (const d of ['/usr/bin', '/usr/local/bin', '/opt/homebrew/bin', '/opt/local/bin']) {
      try { fs.readdirSync(d).filter((f) => /^python3(\.\d+)?$/.test(f)).forEach((f) => cands.push({ p: path.join(d, f), source: d })); } catch { /* ignore */ }
    }
    globVersions(path.join(os.homedir(), '.pyenv', 'versions'), /^\d/, ['bin', 'python']).forEach((p) => cands.push({ p, source: 'pyenv' }));
    globVersions(path.join(os.homedir(), '.local', 'share', 'uv', 'python'), /^cpython/, ['bin', 'python3']).forEach((p) => cands.push({ p, source: 'uv' }));
  }
  const conda = await exec('conda', ['env', 'list', '--json'], { timeoutMs: 15000 });
  if (conda.code === 0) {
    try { for (const e of JSON.parse(conda.stdout).envs || []) { cands.push({ p: venvPython(e).replace(/bin[\\/]python$/, IS_WIN ? 'python.exe' : 'bin/python'), source: 'conda' }); if (IS_WIN) { cands.push({ p: path.join(e, 'python.exe'), source: 'conda' }); } } } catch { /* ignore */ }
  }
  const seen = new Set<string>();
  const out: Found[] = [];
  await Promise.all(cands.filter((c) => fs.existsSync(c.p)).map(async (c) => {
    const real = await realOrSame(c.p);
    if (seen.has(real)) { return; }
    seen.add(real);
    const r = await exec(c.p, ['--version'], { timeoutMs: 6000 });
    const m = /Python\s+(\d+\.\d+\.\d+\S*)/.exec(r.stdout + r.stderr);
    if (m) { out.push({ path: c.p, version: m[1], source: c.source }); }
  }));
  return out.sort((a, b) => b.version.localeCompare(a.version, undefined, { numeric: true }));
}

export function workspaceEnvs(root: string | undefined): { name: string; dir: string; python: string }[] {
  if (!root) { return []; }
  const out: { name: string; dir: string; python: string }[] = [];
  const scan = (base: string) => {
    let entries: string[] = [];
    try { entries = fs.readdirSync(base); } catch { return; }
    for (const e of entries) {
      const dir = path.join(base, e);
      try {
        if (fs.statSync(dir).isDirectory() && (fs.existsSync(path.join(dir, 'pyvenv.cfg')) || fs.existsSync(path.join(dir, 'conda-meta')))) {
          const py = fs.existsSync(venvPython(dir)) ? venvPython(dir) : path.join(dir, 'python.exe');
          out.push({ name: path.relative(root, dir) || e, dir, python: py });
        }
      } catch { /* ignore */ }
    }
  };
  scan(root);
  return out;
}

async function pickInterpreter(c: ToolContext, title: string, includeActive = true): Promise<{ path: string; label: string } | undefined> {
  const items: (vscode.QuickPickItem & { p?: string; manual?: boolean })[] = [];
  const active = await c.svc.py.resolve();
  if (includeActive && active) { items.push({ label: '$(star) Active interpreter', description: `Python ${active.version}`, detail: active.cmd, p: active.cmd }); }
  for (const e of workspaceEnvs(c.root)) { items.push({ label: `$(folder) ${e.name}`, description: 'workspace environment', detail: e.python, p: e.python }); }
  const found = await vscode.window.withProgress({ location: vscode.ProgressLocation.Window, title: 'Python Tools: detecting interpreters...' }, () => detectInterpreters());
  for (const f of found) { items.push({ label: `$(symbol-misc) Python ${f.version}`, description: f.source, detail: f.path, p: f.path }); }
  items.push({ label: '$(edit) Enter interpreter path...', manual: true });
  const pick = await vscode.window.showQuickPick(items, { title, matchOnDetail: true, placeHolder: 'Select a Python interpreter' });
  if (!pick) { return undefined; }
  if (pick.manual) {
    const p = await vscode.window.showInputBox({ prompt: 'Full path to a Python executable', validateInput: (v) => (v && fs.existsSync(v) ? undefined : 'File not found') });
    return p ? { path: p, label: p } : undefined;
  }
  return { path: pick.p as string, label: pick.detail || pick.label };
}

export async function selectInterpreter(c: ToolContext): Promise<boolean> {
  const sel = await pickInterpreter(c, 'Python Tools: Select Interpreter', false);
  if (!sel) { return false; }
  const target = vscode.workspace.workspaceFolders ? vscode.ConfigurationTarget.Workspace : vscode.ConfigurationTarget.Global;
  await vscode.workspace.getConfiguration('pythonTools').update('pythonPath', sel.path, target);
  c.svc.py.invalidate();
  return true;
}

async function interpOf(c: ToolContext, p: string): Promise<Interp> {
  const i = await c.svc.py.probe(p, [], p);
  if (!i) { throw new Error(`Not a working Python interpreter: ${p}`); }
  return i;
}

const EOL: [string, string][] = [['3.8', '2024-10-07'], ['3.9', '2025-10-31'], ['3.10', '2026-10-31'], ['3.11', '2027-10-31'], ['3.12', '2028-10-31'], ['3.13', '2029-10-31'], ['3.14', '2030-10-31']];

async function pipList(c: ToolContext, p: string): Promise<Map<string, string>> {
  const i = await interpOf(c, p);
  const r = await c.svc.py.pip(['list', '--format=json'], { interp: i, timeoutMs: 120000 });
  if (r.code !== 0) { throw new Error(tail(r.stderr || r.error || 'pip list failed', 8)); }
  const m = new Map<string, string>();
  for (const x of JSON.parse(r.stdout)) { m.set(String(x.name).toLowerCase().replace(/[-_.]+/g, '-'), x.version); }
  return m;
}

function infoResult(title: string, out: string, ok: boolean): ToolResult {
  return { title, summary: ok ? 'Completed' : 'Failed', blocks: [notice(ok ? 'ok' : 'bad', ok ? 'Completed successfully.' : 'The command failed.'), { t: 'text', text: tail(out, 60) || '(no output)' }] };
}

export const environmentTools: ToolDef[] = [
  {
    id: 'env.inspect', section: 'environments', title: 'Environment Inspector', description: 'Interpreter, prefix, site-packages and sys.path of the active environment.',
    run: async (c) => { const o = await c.svc.py.helper(c, 'pt_packages.py', 'env-info', [], { needsRoot: false }); return { title: o.title, summary: o.summary, blocks: o.blocks }; },
  },
  {
    id: 'env.detect', section: 'environments', title: 'Detect Python Versions', description: 'Finds every Python on this machine (PATH, pyenv, uv, conda, launcher).',
    run: async () => {
      const found = await detectInterpreters();
      return { title: 'Detect Python Versions', summary: `${found.length} interpreter(s) found`, blocks: [{ t: 'table', columns: ['Version', 'Path', 'Source'], rows: found.map((f) => [f.version, f.path, f.source]) }] };
    },
  },
  {
    id: 'env.switch', section: 'environments', title: 'Switch Interpreter', description: 'Choose the interpreter used by every Python Tools feature.',
    run: async (c) => {
      const ok = await selectInterpreter(c);
      if (!ok) { return undefined; }
      const i = await c.svc.py.require();
      return { title: 'Switch Interpreter', summary: `Now using Python ${i.version}`, blocks: [notice('ok', `Active interpreter: ${i.cmd} (Python ${i.version})`)] };
    },
  },
  {
    id: 'env.create', section: 'environments', title: 'Create Virtual Environment', description: 'Create a venv, uv or conda environment in the workspace.',
    run: async (c) => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const hasUv = (await exec('uv', ['--version'], { timeoutMs: 5000 })).code === 0;
      const hasConda = (await exec('conda', ['--version'], { timeoutMs: 8000 })).code === 0;
      const kinds = [{ label: 'venv', description: 'Standard library, works everywhere' }, ...(hasUv ? [{ label: 'uv', description: 'Fast, uses the uv tool' }] : []), ...(hasConda ? [{ label: 'conda', description: 'conda environment in the workspace' }] : [])];
      const kind = await vscode.window.showQuickPick(kinds, { title: 'Environment type' });
      if (!kind) { return undefined; }
      const name = await vscode.window.showInputBox({ title: 'Environment folder name', value: '.venv', validateInput: (v) => (/^[\w.\-]+$/.test(v) ? (fs.existsSync(path.join(c.root as string, v)) ? 'A folder with this name already exists' : undefined) : 'Use letters, numbers, dot, dash or underscore') });
      if (!name) { return undefined; }
      const target = path.join(c.root, name);
      let r;
      if (kind.label === 'venv') {
        const interp = await pickInterpreter(c, 'Base interpreter for the new environment');
        if (!interp) { return undefined; }
        r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `Creating ${name}...` }, () => exec(interp.path, ['-m', 'venv', target], { cwd: c.root, timeoutMs: 300000 }));
      } else if (kind.label === 'uv') {
        r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `Creating ${name} with uv...` }, () => exec('uv', ['venv', target], { cwd: c.root, timeoutMs: 300000 }));
      } else {
        r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `Creating conda environment...` }, () => exec('conda', ['create', '-y', '-p', target, 'python'], { cwd: c.root, timeoutMs: 900000 }));
      }
      if (r.code !== 0) {
        const hint = /ensurepip|python3-venv/i.test(r.stderr) ? '\nOn Debian/Ubuntu install the venv package: sudo apt install python3-venv' : '';
        return infoResult('Create Virtual Environment', (r.stderr || r.error || '') + hint, false);
      }
      const py = fs.existsSync(venvPython(target)) ? venvPython(target) : path.join(target, 'python.exe');
      const res = infoResult('Create Virtual Environment', `Created ${target}`, true);
      res.after = async () => {
        const use = await vscode.window.showInformationMessage(`Use ${name} as the active interpreter?`, 'Use it', 'Not now');
        if (use === 'Use it') {
          await vscode.workspace.getConfiguration('pythonTools').update('pythonPath', py, vscode.ConfigurationTarget.Workspace);
          c.svc.py.invalidate();
        }
      };
      return res;
    },
  },
  {
    id: 'env.delete', section: 'environments', title: 'Delete Environment', description: 'Remove a virtual environment folder from the workspace (asks first).',
    run: async (c) => {
      const envs = workspaceEnvs(c.root);
      if (!envs.length) { return { title: 'Delete Environment', summary: 'No environments found', blocks: [notice('info', 'No virtual environments were found in the workspace root.')] }; }
      const pick = await vscode.window.showQuickPick(envs.map((e) => ({ label: e.name, description: e.dir, e })), { title: 'Environment to delete' });
      if (!pick) { return undefined; }
      const ok = await vscode.window.showWarningMessage(`Permanently delete "${pick.e.dir}" and everything inside it? This cannot be undone.`, { modal: true }, 'Delete');
      if (ok !== 'Delete') { return undefined; }
      await fs.promises.rm(pick.e.dir, { recursive: true, force: true });
      if (path.resolve(c.svc.py.configuredPath()).startsWith(path.resolve(pick.e.dir))) { await vscode.workspace.getConfiguration('pythonTools').update('pythonPath', '', vscode.ConfigurationTarget.Workspace); }
      c.svc.py.invalidate();
      return { title: 'Delete Environment', summary: `Deleted ${pick.e.name}`, blocks: [notice('ok', `Removed ${pick.e.dir}`)] };
    },
  },
  {
    id: 'env.clone', section: 'environments', title: 'Clone Environment', description: 'Copy the packages of one environment into a new venv.',
    run: async (c) => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const src = await pickInterpreter(c, 'Environment to clone');
      if (!src) { return undefined; }
      const name = await vscode.window.showInputBox({ title: 'New environment folder name', value: '.venv-clone', validateInput: (v) => (/^[\w.\-]+$/.test(v) ? (fs.existsSync(path.join(c.root as string, v)) ? 'Already exists' : undefined) : 'Invalid name') });
      if (!name) { return undefined; }
      const target = path.join(c.root, name);
      return vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Cloning environment...' }, async () => {
        const srcI = await interpOf(c, src.path);
        const freeze = await c.svc.py.pip(['freeze', '--exclude-editable'], { interp: srcI, timeoutMs: 120000 });
        if (freeze.code !== 0) { return infoResult('Clone Environment', freeze.stderr, false); }
        const mk = await exec(src.path, ['-m', 'venv', target], { timeoutMs: 300000 });
        if (mk.code !== 0) { return infoResult('Clone Environment', mk.stderr || mk.error || '', false); }
        const req = path.join(os.tmpdir(), `pt-clone-${Date.now()}.txt`);
        await fs.promises.writeFile(req, freeze.stdout, 'utf8');
        const newI = await interpOf(c, venvPython(target));
        const inst = await c.svc.py.pip(['install', '-r', req], { interp: newI });
        await fs.promises.rm(req, { force: true });
        return infoResult('Clone Environment', inst.code === 0 ? `Cloned into ${target}\n${tail(inst.stdout, 8)}` : inst.stderr, inst.code === 0);
      });
    },
  },
  {
    id: 'env.health', section: 'environments', title: 'Environment Health Check', description: 'Python support status, pip, dependency conflicts and PEP 668.',
    run: async (c) => {
      const i = await c.svc.py.require();
      const info = await c.svc.py.helper(c, 'pt_packages.py', 'env-info', [], { needsRoot: false });
      const inf = info.info as { version: string; venv: boolean; pip: string; managed: boolean; packages: number };
      const rows: (string | number)[][] = [];
      const mm = inf.version.split('.').slice(0, 2).join('.');
      const eol = EOL.find((e) => e[0] === mm);
      if (eol) { const past = new Date(eol[1]).getTime() < Date.now(); rows.push(['Python version', past ? 'warn' : 'ok', `Python ${mm} ${past ? 'reached end of life' : 'is supported until'} ${eol[1]}`]); }
      else { rows.push(['Python version', 'info', `Python ${inf.version}`]); }
      rows.push(['Virtual environment', inf.venv ? 'ok' : 'warn', inf.venv ? 'Isolated environment' : 'System interpreter: installs may affect other tools']);
      rows.push(['pip', inf.pip === 'not installed' ? 'fail' : 'ok', inf.pip]);
      rows.push(['PEP 668', inf.managed ? 'warn' : 'ok', inf.managed ? 'Externally managed: use a virtual environment to install packages' : 'Not externally managed']);
      const chk = await c.svc.py.pip(['check'], { interp: i, timeoutMs: 120000 });
      rows.push(['Dependency conflicts', chk.code === 0 ? 'ok' : 'fail', chk.code === 0 ? 'pip check found no broken requirements' : tail(chk.stdout, 6).replace(/\n/g, '; ')]);
      return { title: 'Environment Health Check', summary: `${rows.filter((r) => r[1] !== 'ok' && r[1] !== 'info').length} item(s) need attention`, blocks: [{ t: 'table', columns: ['Check', 'Status', 'Details'], rows }] };
    },
  },
  {
    id: 'env.compare', section: 'environments', title: 'Environment Comparison', description: 'Diff installed packages between two environments.',
    run: async (c) => {
      const a = await pickInterpreter(c, 'First environment');
      if (!a) { return undefined; }
      const b = await pickInterpreter(c, 'Second environment');
      if (!b) { return undefined; }
      const [ma, mb] = await Promise.all([pipList(c, a.path), pipList(c, b.path)]);
      const rows: (string | number)[][] = [];
      for (const k of new Set([...ma.keys(), ...mb.keys()])) {
        const va = ma.get(k), vb = mb.get(k);
        if (va !== vb) { rows.push([k, va || '-', vb || '-', !va ? 'only in B' : !vb ? 'only in A' : 'version differs']); }
      }
      rows.sort((x, y) => String(x[0]).localeCompare(String(y[0])));
      return { title: 'Environment Comparison', summary: `${rows.length} difference(s)`, blocks: [{ t: 'kv', items: [['A', a.path], ['B', b.path]] }, rows.length ? { t: 'table', columns: ['Package', 'A', 'B', 'Difference'], rows } : notice('ok', 'Both environments have identical packages.')] };
    },
  },
  {
    id: 'env.export', section: 'environments', title: 'Export Environment', description: 'Save the pip freeze of the active environment to a file.',
    run: async (c) => {
      const i = await c.svc.py.require();
      const r = await c.svc.py.pip(['freeze'], { interp: i, timeoutMs: 120000 });
      if (r.code !== 0) { return infoResult('Export Environment', r.stderr, false); }
      const uri = await vscode.window.showSaveDialog({ defaultUri: vscode.Uri.file(path.join(c.root || os.homedir(), 'environment-freeze.txt')), filters: { Text: ['txt'] } });
      if (!uri) { return undefined; }
      await fs.promises.writeFile(uri.fsPath, `# Python ${i.version}\n${r.stdout}`, 'utf8');
      return { title: 'Export Environment', summary: `${r.stdout.split('\n').filter(Boolean).length} packages exported`, blocks: [notice('ok', `Saved to ${uri.fsPath}`), { t: 'text', text: r.stdout }] };
    },
  },
  {
    id: 'env.import', section: 'environments', title: 'Import Environment', description: 'Install packages from a requirements file into the active environment.',
    run: async (c) => {
      const pick = await vscode.window.showOpenDialog({ canSelectMany: false, filters: { Requirements: ['txt', 'in'] }, defaultUri: c.root ? vscode.Uri.file(c.root) : undefined });
      if (!pick) { return undefined; }
      const i = await c.svc.py.require();
      const ok = await vscode.window.showWarningMessage(`Install packages from ${path.basename(pick[0].fsPath)} into ${i.cmd}?`, { modal: true }, 'Install');
      if (ok !== 'Install') { return undefined; }
      return vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Installing requirements...' }, async () => {
        const r = await c.svc.py.pip(['install', '-r', pick[0].fsPath], { interp: i });
        return infoResult('Import Environment', r.code === 0 ? r.stdout : r.stderr || r.error || '', r.code === 0);
      });
    },
  },
  {
    id: 'env.backup', section: 'environments', title: 'Environment Backup', description: 'Save the Python version and exact package versions to .python-tools/backups.',
    run: async (c) => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const i = await c.svc.py.require();
      const m = await pipList(c, i.cmd);
      const dir = path.join(c.root, '.python-tools', 'backups');
      await fs.promises.mkdir(dir, { recursive: true });
      const file = path.join(dir, `env-${new Date().toISOString().replace(/[:.]/g, '-')}.json`);
      await fs.promises.writeFile(file, JSON.stringify({ created: new Date().toISOString(), python: i.version, interpreter: i.cmd, packages: Object.fromEntries(m) }, null, 2), 'utf8');
      return { title: 'Environment Backup', summary: `${m.size} packages saved`, blocks: [notice('ok', `Saved ${path.relative(c.root, file)}`)] };
    },
  },
  {
    id: 'env.recover', section: 'environments', title: 'Environment Recovery', description: 'Reinstall the packages from a saved backup into the active environment.',
    run: async (c) => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const dir = path.join(c.root, '.python-tools', 'backups');
      let files: string[] = [];
      try { files = (await fs.promises.readdir(dir)).filter((f) => f.endsWith('.json')).sort().reverse(); } catch { /* none */ }
      if (!files.length) { return { title: 'Environment Recovery', summary: 'No backups found', blocks: [notice('info', 'Run "Environment Backup" first.')] }; }
      const pick = await vscode.window.showQuickPick(files, { title: 'Backup to restore' });
      if (!pick) { return undefined; }
      const data = JSON.parse(await fs.promises.readFile(path.join(dir, pick), 'utf8')) as { python: string; packages: Record<string, string> };
      const i = await c.svc.py.require();
      const ok = await vscode.window.showWarningMessage(`Install ${Object.keys(data.packages).length} packages from ${pick} into ${i.cmd}? The backup was made with Python ${data.python}; the active one is ${i.version}.`, { modal: true }, 'Restore');
      if (ok !== 'Restore') { return undefined; }
      const req = path.join(os.tmpdir(), `pt-restore-${Date.now()}.txt`);
      await fs.promises.writeFile(req, Object.entries(data.packages).map(([n, v]) => `${n}==${v}`).join('\n'), 'utf8');
      return vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Restoring packages...' }, async () => {
        const r = await c.svc.py.pip(['install', '-r', req], { interp: i });
        await fs.promises.rm(req, { force: true });
        return infoResult('Environment Recovery', r.code === 0 ? r.stdout : r.stderr || r.error || '', r.code === 0);
      });
    },
  },
  {
    id: 'env.cleanup', section: 'environments', title: 'Environment Cleanup', description: 'Purge pip cache, __pycache__ folders and tool caches.',
    run: async (c) => {
      const opts = await vscode.window.showQuickPick([
        { label: 'pip cache', description: 'Run "pip cache purge"', id: 'pip', picked: true },
        { label: '__pycache__ folders', description: 'Delete bytecode caches in the workspace', id: 'pyc', picked: true },
        { label: 'Tool caches', description: '.pytest_cache, .mypy_cache, .ruff_cache', id: 'tools' },
      ], { canPickMany: true, title: 'What should be cleaned?' });
      if (!opts || !opts.length) { return undefined; }
      const ok = await vscode.window.showWarningMessage('Delete the selected caches? They are rebuilt automatically when needed.', { modal: true }, 'Clean');
      if (ok !== 'Clean') { return undefined; }
      const rows: (string | number)[][] = [];
      const ids = opts.map((o) => o.id);
      if (ids.includes('pip')) { const r = await c.svc.py.pip(['cache', 'purge'], { timeoutMs: 60000 }); rows.push(['pip cache', r.code === 0 ? 'cleaned' : 'failed: ' + tail(r.stderr || r.error || '', 2)]); }
      const skip = new Set(['.git', 'node_modules', '.venv', 'venv', 'env']);
      const targets = new Set<string>();
      if (ids.includes('pyc')) { targets.add('__pycache__'); }
      if (ids.includes('tools')) { ['.pytest_cache', '.mypy_cache', '.ruff_cache'].forEach((t) => targets.add(t)); }
      if (targets.size && c.root) {
        let n = 0;
        const walk = async (dir: string): Promise<void> => {
          let ents: fs.Dirent[] = [];
          try { ents = await fs.promises.readdir(dir, { withFileTypes: true }); } catch { return; }
          for (const e of ents) {
            if (!e.isDirectory() || e.isSymbolicLink()) { continue; }
            const full = path.join(dir, e.name);
            if (targets.has(e.name)) { await fs.promises.rm(full, { recursive: true, force: true }); n++; }
            else if (!skip.has(e.name) && !fs.existsSync(path.join(full, 'pyvenv.cfg'))) { await walk(full); }
          }
        };
        await walk(c.root);
        rows.push(['Workspace caches', `${n} folder(s) removed`]);
      }
      return { title: 'Environment Cleanup', summary: 'Cleanup finished', blocks: [{ t: 'table', columns: ['Item', 'Result'], rows }] };
    },
  },
  {
    id: 'env.managers', section: 'environments', title: 'Environment Managers', description: 'Detect pip, venv, conda, Poetry, Pipenv, uv and pyenv and list what they manage.',
    run: async (c) => {
      const tools: [string, string[]][] = [['uv', ['--version']], ['conda', ['--version']], ['poetry', ['--version']], ['pipenv', ['--version']], ['pyenv', ['--version']]];
      const rows: (string | number)[][] = [];
      const blocks: Block[] = [];
      for (const [t, a] of tools) {
        const r = await exec(t, a, { timeoutMs: 15000, cwd: c.root });
        rows.push([t, r.code === 0 ? 'installed' : 'not found', r.code === 0 ? (r.stdout || r.stderr).trim().split('\n')[0] : '']);
      }
      blocks.push({ t: 'table', columns: ['Tool', 'Status', 'Version'], rows });
      const extra: [string, string, string[]][] = [['conda environments', 'conda', ['env', 'list']], ['Poetry environments', 'poetry', ['env', 'list']], ['uv Pythons', 'uv', ['python', 'list', '--only-installed']], ['pyenv versions', 'pyenv', ['versions']]];
      for (const [title, cmd, a] of extra) {
        if (rows.find((r) => r[0] === cmd)?.[1] === 'installed') {
          const r = await exec(cmd, a, { timeoutMs: 20000, cwd: c.root });
          if (r.code === 0 && r.stdout.trim()) { blocks.push({ t: 'text', text: `${title}\n\n${r.stdout.trim()}` }); }
        }
      }
      return { title: 'Environment Managers', summary: `${rows.filter((r) => r[1] === 'installed').length} manager(s) detected`, blocks };
    },
  },
];
