import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { activePythonDoc, tail } from '../core/util';
import { exec } from '../core/python';
import { helperTool, toResult } from './factory';

async function diagnose(c: ToolContext, text: string, source: string): Promise<ToolResult> {
  const tmp = path.join(os.tmpdir(), `pt-trace-${Date.now()}.txt`);
  await fs.promises.writeFile(tmp, text, 'utf8');
  try {
    const o = await c.svc.py.helper(c, 'pt_debug.py', 'traceback', ['--text-file', tmp], { needsRoot: false });
    await c.svc.state.addError({ ts: Date.now(), type: String(o.exc_type || 'Error'), message: String(o.message || ''), file: o.file as string | null, line: o.line as number | null, source });
    return toResult(o);
  } finally { await fs.promises.rm(tmp, { force: true }); }
}

export const debuggingTools: ToolDef[] = [
  {
    id: 'debug.diagnose', section: 'debugging', title: 'Smart Error Diagnosis', description: 'Select or copy a traceback: get the cause, responsible file and line, and a fix.',
    run: async (c) => {
      const ed = vscode.window.activeTextEditor;
      let text = ed && !ed.selection.isEmpty ? ed.document.getText(ed.selection) : '';
      if (!/Traceback|Error/.test(text)) { text = await vscode.env.clipboard.readText(); }
      if (!/Traceback|Error|Exception/.test(text)) {
        return { title: 'Smart Error Diagnosis', summary: 'No traceback found', blocks: [notice('info', 'Select a traceback in the editor (or copy it to the clipboard) and run this tool again.')] };
      }
      return diagnose(c, text, 'traceback');
    },
  },
  {
    id: 'debug.run', section: 'debugging', title: 'Runtime Error Detector', description: 'Run the active file and diagnose any crash automatically.',
    run: async (c) => {
      const doc = await activePythonDoc();
      const ok = await vscode.window.showWarningMessage(`Run ${vscode.workspace.asRelativePath(doc.uri)} with the active interpreter? The script will really execute.`, { modal: true }, 'Run');
      if (ok !== 'Run') { return undefined; }
      const interp = await c.svc.py.require();
      const r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Running script...' }, () => exec(interp.cmd, [...interp.baseArgs, doc.uri.fsPath], { cwd: c.root || path.dirname(doc.uri.fsPath), timeoutMs: 120000 }));
      if (r.code === 0) {
        return { title: 'Runtime Error Detector', summary: 'Ran without errors', blocks: [notice('ok', 'The script finished with exit code 0.'), { t: 'text', text: tail(r.stdout + (r.stderr ? '\n[stderr]\n' + r.stderr : ''), 40) || '(no output)' }] };
      }
      if (r.error === 'Timed out') { return { title: 'Runtime Error Detector', summary: 'Timed out', blocks: [notice('warn', 'The script ran for more than 120 seconds and was stopped. It may contain an infinite loop or wait for input.')] }; }
      if (/Traceback/.test(r.stderr)) {
        const d = await diagnose(c, r.stderr, 'run');
        d.blocks.push({ t: 'text', text: tail(r.stderr, 30) });
        return d;
      }
      return { title: 'Runtime Error Detector', summary: `Exit code ${r.code}`, blocks: [notice('warn', `The script exited with code ${r.code} without a Python traceback.`), { t: 'text', text: tail(r.stderr || r.stdout, 30) }] };
    },
  },
  helperTool('debugging', 'debug.syntax', 'Syntax Error Checker', 'Parses every file and lists syntax errors.', 'pt_debug.py', 'syntax'),
  {
    id: 'debug.imports', section: 'debugging', title: 'Import Error Resolver', description: 'Finds imports that do not resolve in the active environment and offers to install them.',
    run: async (c) => {
      const o = await c.svc.py.helper(c, 'pt_debug.py', 'imports');
      const res = toResult(o);
      const missing = (o.missing || []) as string[];
      if (missing.length) {
        res.after = async () => {
          const pick = await vscode.window.showQuickPick(missing.map((m) => ({ label: m, picked: true })), { canPickMany: true, title: 'Install which packages? Verify the names first.' });
          if (!pick || !pick.length) { return; }
          const r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Installing...' }, () => c.svc.py.pip(['install', ...pick.map((p) => p.label)]));
          if (r.code === 0) { vscode.window.showInformationMessage('Installed. Run the resolver again to confirm.'); }
          else { vscode.window.showErrorMessage('Installation failed: ' + tail(r.stderr || r.error || '', 3)); }
        };
      }
      return res;
    },
  },
  helperTool('debugging', 'debug.undefined', 'Undefined Name Detector', 'Names that are read but never defined (possible NameError).', 'pt_debug.py', 'undefined'),
  helperTool('debugging', 'debug.loops', 'Infinite Loop Detector', 'Loops that look unable to end.', 'pt_debug.py', 'loops'),
  helperTool('debugging', 'debug.nullref', 'Null Reference Analyzer', 'Functions that may return None and unchecked uses of their results.', 'pt_debug.py', 'nullref'),
  helperTool('debugging', 'debug.exceptions', 'Exception Analyzer', 'Which exceptions are raised and caught, with risky handlers.', 'pt_debug.py', 'exceptions'),
  helperTool('debugging', 'debug.memory', 'Memory Leak Detector', 'Static patterns that tend to leak: growing globals, unbounded caches, unclosed files.', 'pt_debug.py', 'memory'),
  {
    id: 'debug.history', section: 'debugging', title: 'Error History and Patterns', description: 'Errors diagnosed in this workspace, grouped by type.',
    run: async (c) => {
      const errs = c.svc.state.errors();
      if (!errs.length) { return { title: 'Error History and Patterns', summary: 'No errors recorded', blocks: [notice('info', 'Errors diagnosed by "Smart Error Diagnosis" and "Runtime Error Detector" are recorded here.')] }; }
      const counts = new Map<string, number>();
      errs.forEach((e) => counts.set(e.type, (counts.get(e.type) || 0) + 1));
      const patterns = Array.from(counts.entries()).sort((a, b) => b[1] - a[1]).map(([t, n]) => [t, n]);
      const fileCounts = new Map<string, number>();
      errs.forEach((e) => { if (e.file) { fileCounts.set(e.file, (fileCounts.get(e.file) || 0) + 1); } });
      const hot = Array.from(fileCounts.entries()).sort((a, b) => b[1] - a[1]).slice(0, 8);
      return {
        title: 'Error History and Patterns', summary: `${errs.length} error(s), most common: ${patterns[0][0]}`,
        blocks: [
          { t: 'table', columns: ['Error type', 'Times'], rows: patterns },
          ...(hot.length ? [{ t: 'table' as const, columns: ['Most error-prone file', 'Errors'], rows: hot.map(([f, n]) => [f, n]), links: hot.map(([f]) => ({ file: f })) }] : []),
          { t: 'table', columns: ['When', 'Type', 'Message', 'File', 'Line', 'Source'], rows: errs.slice(0, 100).map((e) => [new Date(e.ts).toLocaleString(), e.type, e.message.slice(0, 120), e.file || '', e.line ?? null, e.source]), links: errs.slice(0, 100).map((e) => (e.file ? { file: e.file, line: e.line } : null)) },
        ],
      };
    },
  },
];
