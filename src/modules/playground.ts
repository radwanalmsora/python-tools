import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { exec } from '../core/python';
import { tail } from '../core/util';
import { toResult } from './factory';

interface RunRecord { ts: number; label: string; ms: number; code: number; stdout: string; stderr: string }

function dedent(code: string): string {
  const lines = code.replace(/\r\n/g, '\n').split('\n');
  const indents = lines.filter((l) => l.trim()).map((l) => /^[ \t]*/.exec(l)![0].length);
  const n = indents.length ? Math.min(...indents) : 0;
  return lines.map((l) => l.slice(Math.min(n, /^[ \t]*/.exec(l)![0].length))).join('\n');
}

async function writeTemp(ext: string, text: string): Promise<string> {
  const p = path.join(os.tmpdir(), `pt-play-${Date.now()}-${Math.random().toString(36).slice(2)}${ext}`);
  await fs.promises.writeFile(p, text, 'utf8');
  return p;
}

function selectionOrDoc(): { text: string; selection: boolean; editor: vscode.TextEditor } | undefined {
  const ed = vscode.window.activeTextEditor;
  if (!ed) { return undefined; }
  const sel = !ed.selection.isEmpty;
  return { text: sel ? ed.document.getText(ed.selection) : ed.document.getText(), selection: sel, editor: ed };
}

async function runCode(c: ToolContext): Promise<ToolResult | undefined> {
  const src = selectionOrDoc();
  if (!src || !src.text.trim()) { throw new Error('Open a Python file (or select some code) first.'); }
  const interp = await c.svc.py.require();
  const file = await writeTemp('.py', dedent(src.text));
  const t0 = Date.now();
  try {
    const r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Running code...' }, () => exec(interp.cmd, [...interp.baseArgs, file], { cwd: c.root || path.dirname(src.editor.document.uri.fsPath), timeoutMs: 30000 }));
    const ms = Date.now() - t0;
    const rec: RunRecord = { ts: Date.now(), label: src.selection ? `selection of ${path.basename(src.editor.document.fileName)}` : path.basename(src.editor.document.fileName), ms, code: r.code, stdout: r.stdout.slice(-20000), stderr: r.stderr.slice(-20000) };
    const runs = [rec, ...c.svc.state.wsGet<RunRecord[]>('pt.runs', [])].slice(0, 20);
    await c.svc.state.wsSet('pt.runs', runs);
    const timedOut = r.error === 'Timed out';
    return {
      title: 'Quick Python Runner', summary: timedOut ? 'Timed out after 30 s' : r.code === 0 ? `Finished in ${ms} ms` : `Exit code ${r.code}`,
      blocks: [
        notice(timedOut ? 'warn' : r.code === 0 ? 'ok' : 'bad', timedOut ? 'Stopped after 30 seconds. The code may loop forever or wait for input.' : `Exit code ${r.code} in ${ms} ms.`),
        { t: 'text', text: 'stdout\n' + (tail(r.stdout, 200) || '(empty)') },
        ...(r.stderr.trim() ? [{ t: 'text' as const, text: 'stderr\n' + tail(r.stderr, 80) }] : []),
      ],
    };
  } finally { await fs.promises.rm(file, { force: true }); }
}

interface Snippet { name: string; code: string; ts: number }

async function snippets(c: ToolContext): Promise<ToolResult | undefined> {
  const list = c.svc.state.globalGet<Snippet[]>('pt.snippets', []);
  const src = selectionOrDoc();
  const items: (vscode.QuickPickItem & { id: string; s?: Snippet })[] = [];
  if (src && src.selection) { items.push({ label: '$(add) Save selection as snippet...', id: 'save' }); }
  list.forEach((s) => items.push({ label: s.name, description: `${s.code.split('\n').length} line(s)`, detail: s.code.split('\n')[0].slice(0, 100), id: 'open', s }));
  if (!items.length) { return { title: 'Saved Snippets', summary: 'No snippets yet', blocks: [notice('info', 'Select some code in the editor and run this tool again to save it as a snippet.')] }; }
  const pick = await vscode.window.showQuickPick(items, { title: 'Saved snippets' });
  if (!pick) { return undefined; }
  if (pick.id === 'save' && src) {
    const name = await vscode.window.showInputBox({ title: 'Snippet name', validateInput: (v) => (v.trim() ? undefined : 'Enter a name') });
    if (!name) { return undefined; }
    const next = [{ name: name.trim(), code: dedent(src.text), ts: Date.now() }, ...list.filter((s) => s.name !== name.trim())];
    await c.svc.state.globalSet('pt.snippets', next);
    return { title: 'Saved Snippets', summary: `Saved "${name.trim()}"`, blocks: [notice('ok', `Snippet "${name.trim()}" saved (${next.length} total).`)] };
  }
  const s = pick.s as Snippet;
  const act = await vscode.window.showQuickPick(['Insert at cursor', 'Run', 'Copy', 'Delete'], { title: s.name });
  if (!act) { return undefined; }
  if (act === 'Insert at cursor') {
    if (!src) { throw new Error('Open an editor to insert into.'); }
    await src.editor.edit((e) => e.replace(src.editor.selection, s.code));
    return { title: 'Saved Snippets', summary: 'Inserted', blocks: [notice('ok', `Inserted "${s.name}".`)] };
  }
  if (act === 'Copy') { await vscode.env.clipboard.writeText(s.code); return { title: 'Saved Snippets', summary: 'Copied', blocks: [notice('ok', 'Copied to the clipboard.')] }; }
  if (act === 'Delete') { await c.svc.state.globalSet('pt.snippets', list.filter((x) => x.name !== s.name)); return { title: 'Saved Snippets', summary: 'Deleted', blocks: [notice('ok', `Deleted "${s.name}".`)] }; }
  const interp = await c.svc.py.require();
  const file = await writeTemp('.py', s.code);
  try {
    const r = await exec(interp.cmd, [...interp.baseArgs, file], { cwd: c.root, timeoutMs: 30000 });
    return { title: `Snippet: ${s.name}`, summary: r.code === 0 ? 'Finished' : `Exit code ${r.code}`, blocks: [{ t: 'text', text: 'stdout\n' + (tail(r.stdout, 100) || '(empty)') + (r.stderr.trim() ? '\n\nstderr\n' + tail(r.stderr, 40) : '') }] };
  } finally { await fs.promises.rm(file, { force: true }); }
}

export const playgroundTools: ToolDef[] = [
  {
    id: 'play.regex', section: 'playground', title: 'Regex Tester', description: 'Test a Python regular expression against the selection or the active file.',
    run: async (c) => {
      const pattern = await vscode.window.showInputBox({ title: 'Regular expression (Python syntax)', prompt: 'For example: (?P<year>\\d{4})-(\\d{2})', ignoreFocusOut: true });
      if (!pattern) { return undefined; }
      const flags = (await vscode.window.showInputBox({ title: 'Flags (optional)', prompt: 'i = ignore case, m = multiline, s = dot matches newline, x = verbose, a = ASCII', ignoreFocusOut: true })) ?? '';
      let text = selectionOrDoc()?.text;
      if (!text) { text = await vscode.window.showInputBox({ title: 'Text to test', ignoreFocusOut: true }); }
      if (!text) { return undefined; }
      const repl = await vscode.window.showInputBox({ title: 'Replacement (optional)', prompt: 'Leave empty to only list matches. Use \\1 or \\g<name> for groups.', ignoreFocusOut: true });
      const f = await writeTemp('.txt', text);
      try {
        const o = await c.svc.py.helper(c, 'pt_playground.py', 'regex', ['--pattern', pattern, '--flags', flags.replace(/[^imsxa]/g, ''), '--text-file', f, ...(repl ? ['--repl', repl] : [])], { needsRoot: false, timeoutMs: 20000 });
        return toResult(o);
      } finally { await fs.promises.rm(f, { force: true }); }
    },
  },
  {
    id: 'play.json', section: 'playground', title: 'JSON Playground', description: 'Validate and pretty-print JSON from the selection, active file or clipboard.',
    run: async (c) => {
      const src = selectionOrDoc();
      let text = src && src.text.trim() ? src.text : '';
      let fromEditor = !!text;
      if (!text) { text = await vscode.env.clipboard.readText(); fromEditor = false; }
      if (!text.trim()) { throw new Error('Select JSON in the editor or copy it to the clipboard first.'); }
      const f = await writeTemp('.json', text);
      try {
        const o = await c.svc.py.helper(c, 'pt_playground.py', 'json', ['--text-file', f], { needsRoot: false, timeoutMs: 20000 });
        const res = toResult(o);
        const formatted = String(o.formatted || '');
        if (o.valid && formatted && fromEditor && src) {
          res.after = async () => {
            const ok = await vscode.window.showInformationMessage(`Replace the ${src.selection ? 'selection' : 'document'} with the formatted JSON?`, 'Replace', 'No');
            if (ok === 'Replace') {
              const range = src.selection ? src.editor.selection : new vscode.Range(0, 0, src.editor.document.lineCount, 0);
              await src.editor.edit((e) => e.replace(src.editor.document.validateRange(range), formatted));
            }
          };
        }
        return res;
      } finally { await fs.promises.rm(f, { force: true }); }
    },
  },
  { id: 'play.run', section: 'playground', title: 'Quick Python Runner', description: 'Run the selected code (or the whole file) and see stdout, stderr and timing.', run: runCode },
  {
    id: 'play.history', section: 'playground', title: 'Execution History', description: 'The last 20 runs from the Quick Python Runner.',
    run: async (c) => {
      const runs = c.svc.state.wsGet<RunRecord[]>('pt.runs', []);
      if (!runs.length) { return { title: 'Execution History', summary: 'No runs yet', blocks: [notice('info', 'Use the Quick Python Runner and your runs will be listed here.')] }; }
      return { title: 'Execution History', summary: `${runs.length} run(s)`, blocks: [{ t: 'table', columns: ['When', 'Code', 'Result', 'Time (ms)', 'First output line'], rows: runs.map((r) => [new Date(r.ts).toLocaleString(), r.label, r.code === 0 ? 'ok' : 'exit ' + r.code, r.ms, (r.stdout.split('\n')[0] || r.stderr.split('\n').filter(Boolean).pop() || '').slice(0, 80)]) }] };
    },
  },
  {
    id: 'play.compare', section: 'playground', title: 'Output Comparison', description: 'Diff the output of the two most recent Quick Python Runner runs.',
    run: async (c) => {
      const runs = c.svc.state.wsGet<RunRecord[]>('pt.runs', []);
      if (runs.length < 2) { return { title: 'Output Comparison', summary: 'Need two runs', blocks: [notice('info', 'Run code twice with the Quick Python Runner (change the code in between), then compare.')] }; }
      const [cur, prev] = runs;
      const a = await writeTemp('.txt', prev.stdout + (prev.stderr ? '\n[stderr]\n' + prev.stderr : ''));
      const b = await writeTemp('.txt', cur.stdout + (cur.stderr ? '\n[stderr]\n' + cur.stderr : ''));
      try {
        const o = await c.svc.py.helper(c, 'pt_playground.py', 'diff', ['--a-file', a, '--b-file', b, '--a-label', `previous (${prev.label})`, '--b-label', `current (${cur.label})`], { needsRoot: false });
        return toResult(o);
      } finally { await fs.promises.rm(a, { force: true }); await fs.promises.rm(b, { force: true }); }
    },
  },
  { id: 'play.snippets', section: 'playground', title: 'Saved Snippets', description: 'Save, insert, run, copy or delete your own code snippets.', run: snippets },
  {
    id: 'play.repl', section: 'playground', title: 'Interactive Python Console', description: 'Open a Python REPL in the integrated terminal using the active interpreter.',
    run: async (c) => {
      const interp = await c.svc.py.require();
      const t = vscode.window.createTerminal({ name: 'Python Tools REPL', shellPath: interp.cmd, shellArgs: [...interp.baseArgs, '-i'], cwd: c.root });
      t.show();
      return { title: 'Interactive Python Console', summary: 'Terminal opened', blocks: [notice('ok', `REPL started with ${interp.cmd} (Python ${interp.version}).`)] };
    },
  },
];
