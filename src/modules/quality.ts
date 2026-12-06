import * as vscode from 'vscode';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { activePythonDoc, applyLineEdits, ensureModule, tail, LineEdit } from '../core/util';
import { helperTool, toResult } from './factory';

async function available(c: ToolContext, mod: string): Promise<boolean> {
  return (await c.svc.py.run(['-c', `import ${mod}`], { timeoutMs: 20000 })).code === 0;
}

async function pickEngine(c: ToolContext, mods: string[]): Promise<string | undefined> {
  for (const m of mods) { if (await available(c, m)) { return m; } }
  return (await ensureModule(c, mods[0], mods[0])) ? mods[0] : undefined;
}

function changedFiles(text: string): string[] {
  return Array.from(text.matchAll(/(?:Would reformat:|would reformat|ERROR:)\s+(.+?)(?:\s+Imports are incorrectly sorted.*)?$/gim)).map((m) => m[1].trim());
}

function checkThenApply(id: string, title: string, description: string, engines: string[], checkArgs: (e: string) => string[], applyArgs: (e: string) => string[], noun: string): ToolDef {
  return {
    id, section: 'quality', title, description,
    run: async (c): Promise<ToolResult | undefined> => {
      const e = await pickEngine(c, engines);
      if (!e) { return undefined; }
      const r = await c.svc.py.run(checkArgs(e), { cwd: c.root, timeoutMs: 600000 });
      const text = r.stdout + '\n' + r.stderr;
      if (r.code > 1 || r.code < 0) { return { title, summary: 'Failed', blocks: [notice('bad', `${e} failed.`), { t: 'text', text: tail(text, 30) }] }; }
      const files = changedFiles(text);
      if (r.code === 0 && !files.length) { return { title, summary: 'Nothing to change', blocks: [notice('ok', `${e}: every file already ${noun}.`)] }; }
      return {
        title, summary: `${files.length} file(s) would change (${e})`,
        blocks: [{ t: 'table', columns: ['File'], rows: files.map((f) => [f]), links: files.map((f) => ({ file: f })) }, notice('info', 'Nothing has been changed yet. You will be asked before anything is written; use source control to review the result.')],
        after: async () => {
          const ok = await vscode.window.showWarningMessage(`${e} will rewrite ${files.length} file(s) in the workspace. Continue?`, { modal: true }, 'Apply');
          if (ok !== 'Apply') { return; }
          const a = await c.svc.py.run(applyArgs(e), { cwd: c.root, timeoutMs: 600000 });
          if (a.code === 0) { vscode.window.showInformationMessage(`${title}: done. Review the changes in Source Control.`); }
          else { vscode.window.showErrorMessage(`${e} failed: ${tail(a.stderr || a.error || '', 3)}`); }
        },
      };
    },
  };
}

function editTool(id: string, title: string, description: string, command: string): ToolDef {
  return {
    id, section: 'quality', title, description,
    run: async (c) => {
      const doc = await activePythonDoc();
      const o = await c.svc.py.helper(c, 'pt_quality.py', command, ['--file', doc.uri.fsPath]);
      const edits = (o.edits || []) as LineEdit[];
      const res = toResult(o);
      if (edits.length) {
        const ok = await applyLineEdits(doc, edits);
        res.blocks.unshift(notice(ok ? 'ok' : 'bad', ok ? `Applied ${edits.length} edit(s) to ${vscode.workspace.asRelativePath(doc.uri)}. The file is not saved yet: press Ctrl+Z to undo.` : 'The editor refused the edit.'));
      }
      return res;
    },
  };
}

export const qualityTools: ToolDef[] = [
  checkThenApply('quality.format', 'Auto Formatter', 'Format the workspace with Ruff or Black (preview first).', ['ruff', 'black'],
    (e) => (e === 'ruff' ? ['-m', 'ruff', 'format', '--check', '.'] : ['-m', 'black', '--check', '.']),
    (e) => (e === 'ruff' ? ['-m', 'ruff', 'format', '.'] : ['-m', 'black', '.']), 'is formatted'),
  checkThenApply('quality.imports', 'Import Organizer', 'Sort imports with Ruff or isort (preview first).', ['ruff', 'isort'],
    (e) => (e === 'ruff' ? ['-m', 'ruff', 'check', '--select', 'I', '--output-format', 'concise', '.'] : ['-m', 'isort', '--check-only', '--profile', 'black', '.']),
    (e) => (e === 'ruff' ? ['-m', 'ruff', 'check', '--select', 'I', '--fix', '.'] : ['-m', 'isort', '--profile', 'black', '.']), 'has sorted imports'),
  {
    id: 'quality.lint', section: 'quality', title: 'Ruff Lint', description: 'Full linter run with Ruff (PEP 8, pyflakes, bugbear defaults).',
    run: async (c) => {
      if (!(await ensureModule(c, 'ruff', 'ruff'))) { return undefined; }
      const r = await c.svc.py.run(['-m', 'ruff', 'check', '--output-format', 'json', '.'], { cwd: c.root, timeoutMs: 600000 });
      let list: any[] = [];
      try { list = JSON.parse(r.stdout || '[]'); } catch { return { title: 'Ruff Lint', summary: 'Failed', blocks: [notice('bad', 'Ruff did not return JSON.'), { t: 'text', text: tail(r.stderr || r.stdout, 20) }] }; }
      if (!list.length) { return { title: 'Ruff Lint', summary: 'No issues', blocks: [notice('ok', 'Ruff found no problems with its default rules.')] }; }
      const root = c.root || '';
      const rows = list.map((x) => [x.code || '', x.message, String(x.filename).replace(root, '').replace(/^[\\/]/, '').replace(/\\/g, '/'), x.location ? x.location.row : null]);
      return { title: 'Ruff Lint', summary: `${rows.length} issue(s)`, blocks: [{ t: 'table', columns: ['Rule', 'Message', 'File', 'Line'], rows, links: rows.map((r) => ({ file: String(r[2]), line: Number(r[3]) })) }] };
    },
  },
  helperTool('quality', 'quality.pep8', 'PEP 8 Compliance Checker', 'Built-in checks: line length, whitespace, tabs, blank lines (no install needed).', 'pt_quality.py', 'pep8'),
  helperTool('quality', 'quality.naming', 'Naming Convention Checker', 'Functions, arguments, classes and modules against PEP 8 naming.', 'pt_quality.py', 'naming'),
  helperTool('quality', 'quality.docstrings', 'Docstring Validator', 'Missing docstrings and Args sections that do not match the signature.', 'pt_quality.py', 'docstrings'),
  helperTool('quality', 'quality.typehints', 'Type Hint Generator', 'Functions missing annotations, with suggested types.', 'pt_quality.py', 'typehints'),
  helperTool('quality', 'quality.modernize', 'Code Modernizer', 'Legacy patterns and modules removed in newer Python versions.', 'pt_quality.py', 'modernize'),
  helperTool('quality', 'quality.minversion', 'Python Version Compatibility Checker', 'Finds the minimum Python version your code needs.', 'pt_quality.py', 'minversion'),
  editTool('quality.docgen', 'Docstring Generator', 'Insert Google-style docstring stubs in the active file (undoable).', 'docstring-edits'),
  editTool('quality.unused', 'Unused Code Remover', 'Remove unused imports from the active file (undoable).', 'unused-edits'),
];
