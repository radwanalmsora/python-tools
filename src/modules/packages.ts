import * as vscode from 'vscode';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { request } from '../core/http';
import { tail } from '../core/util';
import * as path from 'path';

const NAME_OK = /^[A-Za-z0-9][A-Za-z0-9._\-]*(\[[A-Za-z0-9,._\-]+\])?((==|>=|<=|~=|!=|<|>)[A-Za-z0-9.*+!_\-]+(,(==|>=|<=|~=|!=|<|>)[A-Za-z0-9.*+!_\-]+)*)?$/;

async function installed(c: ToolContext): Promise<{ name: string; version: string }[]> {
  const o = await c.svc.py.helper(c, 'pt_packages.py', 'list', [], { needsRoot: false });
  const t = o.blocks.find((b) => b.t === 'table');
  return t && t.t === 'table' ? t.rows.map((r) => ({ name: String(r[0]), version: String(r[1]) })) : [];
}

function pipResult(title: string, r: { code: number; stdout: string; stderr: string; error?: string }): ToolResult {
  const out = r.code === 0 ? r.stdout : r.stderr || r.error || '';
  const blocks: ToolResult['blocks'] = [notice(r.code === 0 ? 'ok' : 'bad', r.code === 0 ? 'Completed successfully.' : 'pip reported an error.')];
  if (r.code !== 0 && /externally-managed-environment/i.test(out)) {
    blocks.push(notice('warn', 'This interpreter is managed by your operating system (PEP 668). Create a virtual environment (Environments > Create Virtual Environment) and select it, then try again.'));
  }
  blocks.push({ t: 'text', text: tail(out, 50) || '(no output)' });
  return { title, summary: r.code === 0 ? 'Completed' : 'Failed', blocks };
}

async function confirmTarget(c: ToolContext, action: string): Promise<boolean> {
  const interp = await c.svc.py.require();
  if (!(await c.svc.py.isVirtual(interp))) {
    const ok = await vscode.window.showWarningMessage(`The active interpreter is not a virtual environment (${interp.cmd}). ${action} may affect other programs on this machine.`, { modal: true }, 'Continue');
    return ok === 'Continue';
  }
  return true;
}

function withProgress<T>(title: string, fn: () => Promise<T>): Thenable<T> {
  return vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title }, fn);
}

async function pypiInfo(name: string): Promise<any> {
  const r = await request(`https://pypi.org/pypi/${encodeURIComponent(name)}/json`);
  if (r.status === 404) { throw new Error(`"${name}" was not found on PyPI.`); }
  if (r.status !== 200 || !r.json) { throw new Error(`PyPI returned HTTP ${r.status}.`); }
  return r.json;
}

const helperTool = (id: string, title: string, description: string, cmd: string, extra: string[] = [], needsRoot = false): ToolDef => ({
  id, section: 'packages', title, description,
  run: async (c) => { const o = await c.svc.py.helper(c, 'pt_packages.py', cmd, extra, { needsRoot }); return { title: o.title, summary: o.summary, blocks: o.blocks }; },
});

export const packageTools: ToolDef[] = [
  helperTool('pkg.list', 'Installed Packages', 'Every package in the active environment.', 'list'),
  {
    id: 'pkg.install', section: 'packages', title: 'Package Installer', description: 'Install one or more packages with pip.',
    run: async (c) => {
      const v = await vscode.window.showInputBox({ title: 'Install packages', prompt: 'Package names separated by spaces, for example: requests flask==3.0.0', validateInput: (s) => (s.trim() && s.trim().split(/\s+/).every((p) => NAME_OK.test(p)) ? undefined : 'Enter valid package specs such as requests or flask==3.0.0') });
      if (!v) { return undefined; }
      if (!(await confirmTarget(c, 'Installing packages'))) { return undefined; }
      const specs = v.trim().split(/\s+/);
      return withProgress(`Installing ${specs.join(', ')}...`, async () => pipResult('Package Installer', await c.svc.py.pip(['install', ...specs])));
    },
  },
  {
    id: 'pkg.uninstall', section: 'packages', title: 'Package Uninstaller', description: 'Choose installed packages to remove.',
    run: async (c) => {
      const list = await installed(c);
      const pick = await vscode.window.showQuickPick(list.map((p) => ({ label: p.name, description: p.version })), { canPickMany: true, title: 'Packages to uninstall', matchOnDescription: true });
      if (!pick || !pick.length) { return undefined; }
      if (!(await confirmTarget(c, 'Uninstalling packages'))) { return undefined; }
      const ok = await vscode.window.showWarningMessage(`Uninstall ${pick.map((p) => p.label).join(', ')}?`, { modal: true }, 'Uninstall');
      if (ok !== 'Uninstall') { return undefined; }
      return withProgress('Uninstalling...', async () => pipResult('Package Uninstaller', await c.svc.py.pip(['uninstall', '-y', ...pick.map((p) => p.label)])));
    },
  },
  {
    id: 'pkg.outdated', section: 'packages', title: 'Outdated Packages', description: 'Packages with a newer version available.',
    run: async (c) => {
      const r = await withProgress('Checking for updates...', () => c.svc.py.pip(['list', '--outdated', '--format=json'], { timeoutMs: 300000 }));
      if (r.code !== 0) { return pipResult('Outdated Packages', r); }
      const list = JSON.parse(r.stdout) as { name: string; version: string; latest_version: string; latest_filetype: string }[];
      if (!list.length) { return { title: 'Outdated Packages', summary: 'Everything is up to date', blocks: [notice('ok', 'All installed packages are up to date.')] }; }
      return { title: 'Outdated Packages', summary: `${list.length} package(s) can be updated`, blocks: [{ t: 'table', columns: ['Package', 'Installed', 'Latest', 'Type'], rows: list.map((p) => [p.name, p.version, p.latest_version, p.latest_filetype]) }] };
    },
  },
  {
    id: 'pkg.update', section: 'packages', title: 'Package Updater', description: 'Pick outdated packages and upgrade them.',
    run: async (c) => {
      const r = await withProgress('Checking for updates...', () => c.svc.py.pip(['list', '--outdated', '--format=json'], { timeoutMs: 300000 }));
      if (r.code !== 0) { return pipResult('Package Updater', r); }
      const list = JSON.parse(r.stdout) as { name: string; version: string; latest_version: string }[];
      if (!list.length) { return { title: 'Package Updater', summary: 'Everything is up to date', blocks: [notice('ok', 'All installed packages are up to date.')] }; }
      const pick = await vscode.window.showQuickPick(list.map((p) => ({ label: p.name, description: `${p.version} -> ${p.latest_version}` })), { canPickMany: true, title: 'Packages to update' });
      if (!pick || !pick.length) { return undefined; }
      if (!(await confirmTarget(c, 'Updating packages'))) { return undefined; }
      return withProgress('Updating packages...', async () => pipResult('Package Updater', await c.svc.py.pip(['install', '--upgrade', ...pick.map((p) => p.label)])));
    },
  },
  {
    id: 'pkg.search', section: 'packages', title: 'Package Search', description: 'Look up a package on PyPI by name.',
    run: async (c) => {
      const name = await vscode.window.showInputBox({ title: 'PyPI package name', prompt: 'Enter an exact package name (PyPI no longer offers keyword search)', validateInput: (s) => (/^[A-Za-z0-9][A-Za-z0-9._\-]*$/.test(s.trim()) ? undefined : 'Enter a valid package name') });
      if (!name) { return undefined; }
      const j = await pypiInfo(name.trim());
      const i = j.info;
      const rel = Object.keys(j.releases || {}).slice(-12).reverse().map((v) => [v, ((j.releases[v] || [])[0] || {}).upload_time?.slice(0, 10) || '']);
      return {
        title: `PyPI: ${i.name}`, summary: `${i.name} ${i.version}`,
        blocks: [{ t: 'kv', items: [['Name', i.name], ['Latest version', i.version], ['Summary', i.summary || ''], ['License', (i.license || '').split('\n')[0].slice(0, 80)], ['Requires Python', i.requires_python || ''], ['Home page', i.home_page || i.project_url || ''], ['Install', `pip install ${i.name}`]] },
          { t: 'table', columns: ['Recent versions', 'Uploaded'], rows: rel }],
      };
    },
  },
  helperTool('pkg.inspect', 'Package Inspector', 'Metadata, requirements and dependants of an installed package.', 'info', [], false),
  helperTool('pkg.tree', 'Dependency Tree', 'Installed packages and what they depend on.', 'tree'),
  {
    id: 'pkg.versions', section: 'packages', title: 'Version Manager', description: 'Install a specific version of an installed package.',
    run: async (c) => {
      const list = await installed(c);
      const p = await vscode.window.showQuickPick(list.map((x) => ({ label: x.name, description: x.version })), { title: 'Package to change' });
      if (!p) { return undefined; }
      const j = await pypiInfo(p.label);
      const vers = Object.keys(j.releases || {}).filter((v) => (j.releases[v] || []).length && !(j.releases[v][0] || {}).yanked).reverse().slice(0, 60);
      const v = await vscode.window.showQuickPick(vers.map((x) => ({ label: x, description: x === p.description ? 'installed' : '' })), { title: `Version of ${p.label}` });
      if (!v) { return undefined; }
      if (!(await confirmTarget(c, 'Changing a package version'))) { return undefined; }
      return withProgress(`Installing ${p.label}==${v.label}...`, async () => pipResult('Version Manager', await c.svc.py.pip(['install', `${p.label}==${v.label}`])));
    },
  },
  {
    id: 'pkg.conflicts', section: 'packages', title: 'Package Conflict Detector', description: 'Runs pip check to find broken or incompatible requirements.',
    run: async (c) => {
      const r = await c.svc.py.pip(['check'], { timeoutMs: 120000 });
      if (r.code === 0) { return { title: 'Package Conflict Detector', summary: 'No conflicts', blocks: [notice('ok', 'No broken requirements found.')] }; }
      const rows = r.stdout.split(/\r?\n/).filter(Boolean).map((l) => [l]);
      return { title: 'Package Conflict Detector', summary: `${rows.length} conflict(s)`, blocks: [{ t: 'table', columns: ['Conflict'], rows }, notice('info', 'Fix by installing a compatible version with the Version Manager, then re-run this check.')] };
    },
  },
  helperTool('pkg.unused', 'Unused Packages', 'Installed packages your project never imports.', 'unused', [], true),
  {
    id: 'pkg.requirements', section: 'packages', title: 'Requirements Generator', description: 'Build requirements.txt from the imports in your project.',
    run: async (c) => {
      const o = await c.svc.py.helper(c, 'pt_packages.py', 'requirements');
      const reqs = String(o.requirements || '');
      return {
        title: o.title, summary: o.summary, blocks: o.blocks,
        after: async () => {
          if (!reqs.trim() || !c.root) { return; }
          const uri = vscode.Uri.file(path.join(c.root, 'requirements.txt'));
          const pick = await vscode.window.showInformationMessage('Save these as requirements.txt in the workspace root?', 'Save', 'Not now');
          if (pick !== 'Save') { return; }
          try { await vscode.workspace.fs.stat(uri); const o2 = await vscode.window.showWarningMessage('requirements.txt exists. Overwrite it?', { modal: true }, 'Overwrite'); if (o2 !== 'Overwrite') { return; } } catch { /* does not exist */ }
          await vscode.workspace.fs.writeFile(uri, Buffer.from(reqs, 'utf8'));
          await vscode.window.showTextDocument(uri, { preview: false });
        },
      };
    },
  },
  {
    id: 'pkg.validate', section: 'packages', title: 'Requirements Validator', description: 'Check a requirements file for syntax, pins and drift.',
    run: async (c) => {
      const files = await vscode.workspace.findFiles('**/requirements*.txt', '**/{node_modules,.venv,venv,env}/**', 20);
      if (!files.length) { return { title: 'Requirements Validator', summary: 'No requirements file found', blocks: [notice('info', 'No requirements*.txt file was found in the workspace.')] }; }
      let file = files[0];
      if (files.length > 1) {
        const pick = await vscode.window.showQuickPick(files.map((f) => ({ label: vscode.workspace.asRelativePath(f), f })), { title: 'Requirements file' });
        if (!pick) { return undefined; }
        file = pick.f;
      }
      const o = await c.svc.py.helper(c, 'pt_packages.py', 'validate', ['--file', file.fsPath]);
      return { title: o.title, summary: o.summary, blocks: o.blocks };
    },
  },
  helperTool('pkg.locks', 'Lock File Inspector', 'Detect and inspect poetry.lock, uv.lock, Pipfile.lock and more.', 'locks', [], true),
  helperTool('pkg.sizes', 'Package Size Analyzer', 'Disk usage of every installed package.', 'sizes'),
  helperTool('pkg.licenses', 'License Checker', 'Licenses of installed packages, with copyleft and unknown flags.', 'licenses'),
];

// The inspector needs a package name: wrap it with an input prompt.
const inspector = packageTools.find((t) => t.id === 'pkg.inspect') as ToolDef;
inspector.run = async (c) => {
  const list = await installed(c);
  const p = await vscode.window.showQuickPick(list.map((x) => ({ label: x.name, description: x.version })), { title: 'Package to inspect' });
  if (!p) { return undefined; }
  const o = await c.svc.py.helper(c, 'pt_packages.py', 'info', ['--name', p.label], { needsRoot: false });
  return { title: o.title, summary: o.summary, blocks: o.blocks };
};
