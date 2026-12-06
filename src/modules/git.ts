import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, Cell, notice } from '../core/types';
import { exec } from '../core/python';
import { offerSave } from '../core/util';

async function git(c: ToolContext, args: string[], timeoutMs = 60000): Promise<{ code: number; out: string; err: string }> {
  const r = await exec('git', args, { cwd: c.root, timeoutMs });
  if (r.error && /Command not found/.test(r.error)) { throw new Error('Git is not installed or not on PATH.'); }
  return { code: r.code, out: r.stdout, err: r.stderr };
}

async function requireRepo(c: ToolContext): Promise<void> {
  if (!c.root) { throw new Error('Open a folder first.'); }
  const r = await git(c, ['rev-parse', '--is-inside-work-tree']);
  if (r.code !== 0 || r.out.trim() !== 'true') { throw new Error('This folder is not a Git repository. Run "git init" first.'); }
}

async function hasCommits(c: ToolContext): Promise<boolean> { return (await git(c, ['rev-parse', '--verify', 'HEAD'])).code === 0; }

const STATUS_NAMES: Record<string, string> = { M: 'modified', A: 'added', D: 'deleted', R: 'renamed', C: 'copied', U: 'conflict', '?': 'untracked' };

function gitTool(id: string, title: string, description: string, run: (c: ToolContext) => Promise<ToolResult | undefined>): ToolDef {
  return { id, section: 'git', title, description, run: async (c) => { await requireRepo(c); return run(c); } };
}

const GITIGNORE = [
  '# Byte-compiled / cache', '__pycache__/', '*.py[cod]', '*$py.class', '.pytest_cache/', '.mypy_cache/', '.ruff_cache/', '.hypothesis/', '.ipynb_checkpoints/',
  '# Virtual environments', '.venv/', 'venv/', 'env/', 'ENV/', '# Environment and secrets', '.env', '.env.*', '!.env.example', '*.pem', '*.key',
  '# Packaging and build', 'build/', 'dist/', '*.egg-info/', '.eggs/', 'wheels/', '*.whl', '# Test and coverage', '.coverage', '.coverage.*', 'htmlcov/', '.tox/', '.nox/', 'coverage.xml',
  '# Editors and OS', '.idea/', '.DS_Store', 'Thumbs.db', '# Tool output', '.python-tools/',
];

function parseSemver(v: string): [number, number, number] | undefined {
  const m = /^(\d+)\.(\d+)\.(\d+)$/.exec(v.trim());
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : undefined;
}

export const gitTools: ToolDef[] = [
  gitTool('git.status', 'Git Status Dashboard', 'Branch, ahead/behind, staged and modified files, last commit.', async (c) => {
    const r = await git(c, ['status', '--porcelain=v1', '-b']);
    const lines = r.out.split(/\r?\n/).filter(Boolean);
    const head = (lines.shift() || '').replace(/^## /, '');
    const ahead = /ahead (\d+)/.exec(head), behind = /behind (\d+)/.exec(head);
    const rows: Cell[][] = [];
    const links: { file: string }[] = [];
    let staged = 0, modified = 0, untracked = 0;
    for (const ln of lines) {
      const x = ln[0], y = ln[1], file = ln.slice(3).replace(/^.* -> /, '').replace(/^"|"$/g, '');
      if (x === '?') { untracked++; } else { if (x !== ' ') { staged++; } if (y !== ' ') { modified++; } }
      rows.push([x === '?' ? 'untracked' : STATUS_NAMES[x !== ' ' ? x : y] || 'changed', x !== ' ' && x !== '?' ? 'staged' : '', file]);
      links.push({ file });
    }
    const last = await git(c, ['log', '-1', '--format=%h%x09%an%x09%ar%x09%s']);
    const lp = last.out.trim().split('\t');
    return {
      title: 'Git Status Dashboard', summary: `${head.split('...')[0]}: ${lines.length} change(s)`,
      blocks: [
        { t: 'stats', items: [{ label: 'Branch', value: head.split('...')[0].split(' ')[0] }, { label: 'Ahead', value: ahead ? ahead[1] : 0 }, { label: 'Behind', value: behind ? behind[1] : 0, tone: behind ? 'warn' : 'ok' }, { label: 'Staged', value: staged }, { label: 'Modified', value: modified }, { label: 'Untracked', value: untracked }] },
        ...(lp.length >= 4 ? [{ t: 'kv' as const, items: [['Last commit', `${lp[0]} ${lp[3]}`], ['Author', lp[1]], ['When', lp[2]]] as [string, string][] }] : []),
        rows.length ? { t: 'table', columns: ['Status', 'Stage', 'File'], rows, links } : notice('ok', 'Working tree is clean.'),
      ],
    };
  }),
  gitTool('git.branches', 'Branch Inspector', 'Branches with last activity, upstream state and stale or merged flags.', async (c) => {
    const fmt = '%(refname:short)%09%(committerdate:unix)%09%(upstream:short)%09%(upstream:track)%09%(HEAD)%09%(subject)';
    const r = await git(c, ['for-each-ref', 'refs/heads', `--format=${fmt}`]);
    const merged = new Set((await git(c, ['branch', '--merged'])).out.split(/\r?\n/).map((s) => s.replace('*', '').trim()).filter(Boolean));
    const now = Date.now() / 1000;
    const rows = r.out.split(/\r?\n/).filter(Boolean).map((ln) => {
      const [name, ts, up, track, cur, subj] = ln.split('\t');
      const age = Math.floor((now - Number(ts)) / 86400);
      const flags = [cur === '*' ? 'current' : '', age > 90 ? 'stale' : '', merged.has(name) && cur !== '*' ? 'merged' : ''].filter(Boolean).join(', ');
      return [name, age + ' days ago', up || '-', track || '', flags, (subj || '').slice(0, 70)] as Cell[];
    });
    if (!rows.length) { return { title: 'Branch Inspector', summary: 'No branches', blocks: [notice('info', 'No local branches yet. Make a first commit.')] }; }
    return { title: 'Branch Inspector', summary: `${rows.length} branch(es)`, blocks: [{ t: 'table', columns: ['Branch', 'Last commit', 'Upstream', 'Tracking', 'Flags', 'Last subject'], rows }, notice('info', 'Branches flagged "merged" or "stale" are candidates for deletion. Nothing is deleted by this tool.')] };
  }),
  gitTool('git.history', 'Commit History', 'The latest 100 commits.', async (c) => {
    if (!(await hasCommits(c))) { return { title: 'Commit History', summary: 'No commits', blocks: [notice('info', 'This repository has no commits yet.')] }; }
    const r = await git(c, ['log', '-n', '100', '--date=short', '--pretty=format:%h%x09%an%x09%ad%x09%s']);
    const rows = r.out.split(/\r?\n/).filter(Boolean).map((l) => l.split('\t') as Cell[]);
    return { title: 'Commit History', summary: `${rows.length} commit(s) shown`, blocks: [{ t: 'table', columns: ['Commit', 'Author', 'Date', 'Message'], rows }] };
  }),
  gitTool('git.changes', 'Change Analyzer', 'Lines added and removed since the last commit, plus 90-day hotspots.', async (c) => {
    const withHead = await hasCommits(c);
    const d = await git(c, withHead ? ['diff', 'HEAD', '--numstat'] : ['diff', '--numstat']);
    const rows: Cell[][] = [], links: { file: string }[] = [];
    let add = 0, del = 0;
    for (const ln of d.out.split(/\r?\n/).filter(Boolean)) {
      const [a, b, f] = ln.split('\t');
      const na = a === '-' ? 0 : Number(a), nb = b === '-' ? 0 : Number(b);
      add += na; del += nb;
      rows.push([f, na, nb, na + nb]); links.push({ file: f });
    }
    rows.sort((x, y) => Number(y[3]) - Number(x[3]));
    const blocks: ToolResult['blocks'] = [{ t: 'stats', items: [{ label: 'Files changed', value: rows.length }, { label: 'Lines added', value: add, tone: 'ok' }, { label: 'Lines removed', value: del, tone: del ? 'warn' : 'ok' }] }];
    blocks.push(rows.length ? { t: 'table', columns: ['File', 'Added', 'Removed', 'Total'], rows, links: links.slice(0, rows.length) } : notice('ok', 'No uncommitted changes to tracked files.'));
    if (withHead) {
      const h = await git(c, ['log', '--since=90.days', '--name-only', '--pretty=format:']);
      const cnt = new Map<string, number>();
      h.out.split(/\r?\n/).filter(Boolean).forEach((f) => cnt.set(f, (cnt.get(f) || 0) + 1));
      const hot = Array.from(cnt.entries()).sort((a, b) => b[1] - a[1]).slice(0, 15);
      if (hot.length) { blocks.push({ t: 'table', columns: ['Hotspot (commits in 90 days)', 'Commits'], rows: hot.map(([f, n]) => [f, n]), links: hot.map(([f]) => ({ file: f })) }); }
    }
    return { title: 'Change Analyzer', summary: `${rows.length} file(s), +${add} -${del}`, blocks };
  }),
  gitTool('git.health', 'Git Repository Health', 'Checks .gitignore, tracked junk, large files, remotes and stale branches.', async (c) => {
    const rows: Cell[][] = [];
    const root = c.root as string;
    rows.push(['.gitignore', fs.existsSync(path.join(root, '.gitignore')) ? 'ok' : 'warn', fs.existsSync(path.join(root, '.gitignore')) ? 'Present' : 'Missing: use the .gitignore Generator']);
    const files = (await git(c, ['ls-files'])).out.split(/\r?\n/).filter(Boolean);
    const junk = files.filter((f) => /(^|\/)(__pycache__|\.venv|venv|node_modules|\.mypy_cache|\.pytest_cache)\//.test(f) || /\.pyc$/.test(f) || /(^|\/)\.env$/.test(f));
    rows.push(['Tracked junk or secrets', junk.length ? 'fail' : 'ok', junk.length ? `${junk.length} file(s), for example ${junk.slice(0, 3).join(', ')}. Untrack with: git rm -r --cached <path>` : 'None']);
    const big: string[] = [];
    for (const f of files.slice(0, 5000)) { try { if (fs.statSync(path.join(root, f)).size > 5 * 1024 * 1024) { big.push(f); } } catch { /* removed file */ } }
    rows.push(['Large files (>5 MB)', big.length ? 'warn' : 'ok', big.length ? big.slice(0, 5).join(', ') : 'None']);
    const st = await git(c, ['status', '--porcelain']);
    const n = st.out.split(/\r?\n/).filter(Boolean).length;
    rows.push(['Uncommitted changes', n > 50 ? 'warn' : 'ok', `${n} file(s)`]);
    const rem = await git(c, ['remote', '-v']);
    rows.push(['Remote', rem.out.trim() ? 'ok' : 'warn', rem.out.trim() ? rem.out.trim().split(/\r?\n/)[0] : 'No remote configured: your work exists only on this machine']);
    if (await hasCommits(c)) {
      const last = await git(c, ['log', '-1', '--format=%ct']);
      const days = Math.floor((Date.now() / 1000 - Number(last.out.trim())) / 86400);
      rows.push(['Last commit', days > 180 ? 'warn' : 'ok', `${days} day(s) ago`]);
    }
    const bad = rows.filter((r) => r[1] === 'fail' || r[1] === 'warn').length;
    return { title: 'Git Repository Health', summary: `${bad} item(s) need attention`, blocks: [{ t: 'table', columns: ['Check', 'Status', 'Details'], rows }] };
  }),
  gitTool('git.ignore', '.gitignore Generator', 'Add the standard Python ignore rules to .gitignore (keeps your lines).', async (c) => {
    const file = path.join(c.root as string, '.gitignore');
    const existing = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
    const have = new Set(existing.split(/\r?\n/).map((s) => s.trim()));
    const missing = GITIGNORE.filter((l) => l.startsWith('#') || !have.has(l));
    const rules = missing.filter((l) => !l.startsWith('#'));
    if (!rules.length) { return { title: '.gitignore Generator', summary: 'Already complete', blocks: [notice('ok', 'Your .gitignore already contains all the standard Python rules.')] }; }
    const ok = await vscode.window.showInformationMessage(`Add ${rules.length} rule(s) to .gitignore? Existing lines are kept.`, 'Add', 'Cancel');
    if (ok !== 'Add') { return undefined; }
    const block = '\n# Added by Python Tools\n' + missing.filter((l, i, a) => !(l.startsWith('#') && (i === a.length - 1 || a[i + 1].startsWith('#')))).join('\n') + '\n';
    await fs.promises.writeFile(file, existing + (existing && !existing.endsWith('\n') ? '\n' : '') + block, 'utf8');
    return { title: '.gitignore Generator', summary: `${rules.length} rule(s) added`, blocks: [notice('ok', 'Updated .gitignore.'), { t: 'text', text: rules.join('\n') }], after: async () => { await vscode.window.showTextDocument(vscode.Uri.file(file), { preview: false }); } };
  }),
  gitTool('git.releaseNotes', 'Release Notes Generator', 'Group commits since the last tag by type (feat, fix, docs...) into Markdown.', async (c) => {
    if (!(await hasCommits(c))) { return { title: 'Release Notes Generator', summary: 'No commits', blocks: [notice('info', 'This repository has no commits yet.')] }; }
    const tag = await git(c, ['describe', '--tags', '--abbrev=0']);
    const base = tag.code === 0 ? tag.out.trim() : '';
    const r = await git(c, ['log', ...(base ? [`${base}..HEAD`] : ['-n', '300']), '--pretty=format:%s']);
    const groups: Record<string, string[]> = {};
    const names: Record<string, string> = { feat: 'Features', fix: 'Bug fixes', perf: 'Performance', refactor: 'Refactoring', docs: 'Documentation', test: 'Tests', build: 'Maintenance', ci: 'Maintenance', chore: 'Maintenance', style: 'Maintenance' };
    for (const s of r.out.split(/\r?\n/).filter(Boolean)) {
      const m = /^(\w+)(\([^)]+\))?(!)?:\s*(.+)$/.exec(s);
      const g = m && names[m[1].toLowerCase()] ? names[m[1].toLowerCase()] : 'Other changes';
      (groups[g] = groups[g] || []).push(m && names[m[1].toLowerCase()] ? `${m[2] ? m[2].slice(1, -1) + ': ' : ''}${m[4]}${m[3] ? ' (breaking)' : ''}` : s);
    }
    const order = ['Features', 'Bug fixes', 'Performance', 'Refactoring', 'Documentation', 'Tests', 'Maintenance', 'Other changes'];
    const md = [`# Release notes${base ? ` (since ${base})` : ''}`, ''];
    for (const g of order) { if (groups[g]) { md.push(`## ${g}`, '', ...groups[g].map((x) => `- ${x}`), ''); } }
    const content = md.join('\n');
    const total = Object.values(groups).reduce((n, a) => n + a.length, 0);
    return { title: 'Release Notes Generator', summary: `${total} commit(s)${base ? ' since ' + base : ''}`, blocks: [notice('info', 'Commits that do not follow the "type: message" convention are listed under Other changes.'), { t: 'text', text: content }], after: () => offerSave(c.root, 'RELEASE_NOTES.md', content) };
  }),
  gitTool('git.bump', 'Version Bump Assistant', 'Find the version in pyproject.toml, setup.py or __version__ and bump it.', async (c) => {
    const root = c.root as string;
    const cands: { file: string; re: RegExp }[] = [
      { file: 'pyproject.toml', re: /^(\s*version\s*=\s*")(\d+\.\d+\.\d+)(")/m },
      { file: 'setup.py', re: /(version\s*=\s*['"])(\d+\.\d+\.\d+)(['"])/ },
    ];
    const inits = await vscode.workspace.findFiles('{**/__init__.py,**/_version.py,**/version.py}', '**/{node_modules,.venv,venv,env,site-packages,tests}/**', 40);
    inits.forEach((u) => cands.push({ file: path.relative(root, u.fsPath), re: /^(__version__\s*=\s*['"])(\d+\.\d+\.\d+)(['"])/m }));
    const found: { file: string; version: string; re: RegExp }[] = [];
    for (const cd of cands) {
      const full = path.join(root, cd.file);
      if (!fs.existsSync(full)) { continue; }
      const m = cd.re.exec(fs.readFileSync(full, 'utf8'));
      if (m) { found.push({ file: cd.file, version: m[2], re: cd.re }); }
    }
    if (!found.length) { return { title: 'Version Bump Assistant', summary: 'No version found', blocks: [notice('info', 'No "x.y.z" version was found in pyproject.toml, setup.py or a __version__ assignment.')] }; }
    const cur = parseSemver(found[0].version) as [number, number, number];
    const kinds = [{ label: 'patch', n: [cur[0], cur[1], cur[2] + 1] }, { label: 'minor', n: [cur[0], cur[1] + 1, 0] }, { label: 'major', n: [cur[0] + 1, 0, 0] }];
    const pick = await vscode.window.showQuickPick(kinds.map((k) => ({ label: k.label, description: `${found[0].version} -> ${k.n.join('.')}`, n: k.n })), { title: 'Bump version' });
    if (!pick) { return undefined; }
    const next = pick.n.join('.');
    const ok = await vscode.window.showWarningMessage(`Change the version to ${next} in ${found.length} file(s): ${found.map((f) => f.file).join(', ')}?`, { modal: true }, 'Bump');
    if (ok !== 'Bump') { return undefined; }
    const rows: Cell[][] = [];
    for (const f of found) {
      const full = path.join(root, f.file);
      const txt = fs.readFileSync(full, 'utf8');
      await fs.promises.writeFile(full, txt.replace(f.re, (_m, a: string, _v: string, b: string) => a + next + b), 'utf8');
      rows.push([f.file, f.version, next]);
    }
    return { title: 'Version Bump Assistant', summary: `${found[0].version} -> ${next}`, blocks: [{ t: 'table', columns: ['File', 'Old', 'New'], rows, links: rows.map((r) => ({ file: String(r[0]) })) }, notice('info', 'Files were edited but not committed. Review with git diff, then commit and tag.')] };
  }),
  gitTool('git.deps', 'Dependency Change Tracker', 'Which packages were added, removed or changed since the last commit.', async (c) => {
    if (!(await hasCommits(c))) { return { title: 'Dependency Change Tracker', summary: 'No commits', blocks: [notice('info', 'Commit your dependency files first so there is something to compare against.')] }; }
    const d = await git(c, ['diff', 'HEAD', '--unified=0', '--', 'requirements*.txt', '*/requirements*.txt', 'pyproject.toml', 'Pipfile']);
    const before = new Map<string, string>(), after = new Map<string, string>();
    for (const ln of d.out.split(/\r?\n/)) {
      if (!/^[+-][^+-]/.test(ln)) { continue; }
      const sign = ln[0];
      const m = /^[+-]\s*["']?([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*((?:==|>=|<=|~=|!=|<|>|=)[^"',\s]*(?:,\s*(?:==|>=|<=|~=|!=|<|>)[^"',\s]*)*)?["']?,?\s*$/.exec(ln);
      if (!m) { continue; }
      (sign === '-' ? before : after).set(m[1].toLowerCase(), m[2] || '(any)');
    }
    const names = new Set([...before.keys(), ...after.keys()]);
    const rows: Cell[][] = Array.from(names).sort().map((n) => [n, before.get(n) || '-', after.get(n) || '-', !before.has(n) ? 'added' : !after.has(n) ? 'removed' : 'changed']);
    if (!rows.length) { return { title: 'Dependency Change Tracker', summary: 'No dependency changes', blocks: [notice('ok', 'No package changes in requirements*.txt, pyproject.toml or Pipfile since the last commit.')] }; }
    return { title: 'Dependency Change Tracker', summary: `${rows.length} package(s) changed`, blocks: [{ t: 'table', columns: ['Package', 'Before', 'After', 'Change'], rows }] };
  }),
];
