import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, Cell, notice } from '../core/types';
import { exec } from '../core/python';
import { tail } from '../core/util';
import { toResult } from './factory';

async function pickFolder(c: ToolContext, label: string): Promise<string | undefined> {
  const r = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, canSelectMany: false, openLabel: label, defaultUri: c.root ? vscode.Uri.file(c.root) : undefined });
  return r ? r[0].fsPath : undefined;
}

async function pickPyScript(): Promise<string | undefined> {
  const ed = vscode.window.activeTextEditor;
  if (ed && ed.document.languageId === 'python' && ed.document.uri.scheme === 'file') { if (ed.document.isDirty) { await ed.document.save(); } return ed.document.uri.fsPath; }
  const files = await vscode.workspace.findFiles('**/*.py', '**/{node_modules,.venv,venv,env,site-packages}/**', 300);
  const p = await vscode.window.showQuickPick(files.map((f) => ({ label: vscode.workspace.asRelativePath(f), f })), { title: 'Script' });
  return p ? p.f.fsPath : undefined;
}

async function cronResult(c: ToolContext, expr: string): Promise<ToolResult> {
  return toResult(await c.svc.py.helper(c, 'pt_automation.py', 'cron', ['--expr', expr], { needsRoot: false }));
}

async function previewThenApply(c: ToolContext, title: string, args: string[], folder: string): Promise<ToolResult> {
  const prev = await c.svc.py.helper(c, 'pt_automation.py', args[0], args.slice(1), { needsRoot: true });
  const res = toResult(prev);
  const count = Number(prev.count || 0);
  if (count > 0) {
    res.after = async () => {
      const ok = await vscode.window.showWarningMessage(`${title}: apply ${count} change(s) in ${folder}? An undo file will be saved.`, { modal: true }, 'Apply');
      if (ok !== 'Apply') { return; }
      const done = await c.svc.py.helper(c, 'pt_automation.py', args[0], [...args.slice(1), '--apply'], { needsRoot: true });
      const msg = done.blocks.find((b) => b.t === 'notice');
      vscode.window.showInformationMessage(msg && msg.t === 'notice' ? msg.text : 'Done.');
    };
  }
  return res;
}

let watcher: { w: vscode.FileSystemWatcher; events: Cell[][]; glob: string; status: vscode.StatusBarItem } | undefined;

export const automationTools: ToolDef[] = [
  {
    id: 'auto.cron', section: 'automation', title: 'Cron Expression Builder', description: 'Explain a cron expression in plain English, see the next run times, or build one from a preset.',
    run: async (c) => {
      const mode = await vscode.window.showQuickPick([{ label: 'Explain an expression', id: 'explain' }, { label: 'Build from a preset', id: 'build' }], { title: 'Cron' });
      if (!mode) { return undefined; }
      if ((mode as any).id === 'explain') {
        const e = await vscode.window.showInputBox({ title: 'Cron expression', prompt: 'minute hour day-of-month month day-of-week (or @daily, @hourly...)', value: '*/15 * * * *', ignoreFocusOut: true });
        return e ? cronResult(c, e) : undefined;
      }
      const preset = await vscode.window.showQuickPick(['Every N minutes', 'Every hour', 'Every day at a time', 'Weekdays at a time', 'Every week (Monday) at a time', 'First day of every month at a time'], { title: 'Preset' });
      if (!preset) { return undefined; }
      const num = async (title: string, def: string, re: RegExp, msg: string) => vscode.window.showInputBox({ title, value: def, validateInput: (v) => (re.test(v) ? undefined : msg) });
      let expr = '0 * * * *';
      if (preset === 'Every N minutes') { const n = await num('Every how many minutes? (1-59)', '15', /^([1-9]|[1-5]\d)$/, 'Enter 1 to 59'); if (!n) { return undefined; } expr = `*/${n} * * * *`; }
      else if (preset !== 'Every hour') {
        const t = await num('Time (HH:MM, 24-hour)', '09:00', /^([01]?\d|2[0-3]):[0-5]\d$/, 'Use HH:MM, for example 09:30');
        if (!t) { return undefined; }
        const [h, m] = t.split(':').map(Number);
        expr = preset === 'Every day at a time' ? `${m} ${h} * * *` : preset === 'Weekdays at a time' ? `${m} ${h} * * 1-5` : preset.startsWith('Every week') ? `${m} ${h} * * 1` : `${m} ${h} 1 * *`;
      }
      return cronResult(c, expr);
    },
  },
  {
    id: 'auto.scheduler', section: 'automation', title: 'Python Script Scheduler', description: 'Generate the crontab or Windows schtasks command to run a script on a schedule (copy and run it yourself).',
    run: async (c) => {
      const script = await pickPyScript();
      if (!script) { return undefined; }
      const expr = await vscode.window.showInputBox({ title: 'Schedule (cron expression)', value: '0 9 * * *', ignoreFocusOut: true });
      if (!expr) { return undefined; }
      const interp = await c.svc.py.require();
      const cron = await cronResult(c, expr);
      if (cron.summary === 'Invalid expression') { return cron; }
      const log = path.join(path.dirname(script), path.basename(script, '.py') + '.log');
      const cronLine = `${expr} cd "${path.dirname(script)}" && "${interp.cmd}" "${script}" >> "${log}" 2>&1`;
      const m = /^(\d{1,2}) (\d{1,2}) \* \* \*$/.exec(expr.trim());
      const win = m
        ? `schtasks /Create /SC DAILY /TN "PythonTools_${path.basename(script, '.py')}" /ST ${m[2].padStart(2, '0')}:${m[1].padStart(2, '0')} /TR "\\"${interp.cmd}\\" \\"${script}\\""`
        : 'Windows Task Scheduler cannot express this schedule with one schtasks command. Create the task in the Task Scheduler app using the interpreter and script paths above.';
      return {
        title: 'Python Script Scheduler', summary: 'Commands generated (nothing was installed)',
        blocks: [notice('info', 'Python Tools never edits your system schedulers. Review and run the command yourself.'), ...cron.blocks, { t: 'text', text: 'Linux / macOS: add this line with "crontab -e"\n\n' + cronLine }, { t: 'text', text: 'Windows (Command Prompt):\n\n' + win }],
      };
    },
  },
  {
    id: 'auto.tasks', section: 'automation', title: 'Task Runner', description: 'Run named commands from .python-tools/tasks.json in the integrated terminal.',
    run: async (c) => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const file = path.join(c.root, '.python-tools', 'tasks.json');
      if (!fs.existsSync(file)) {
        const ok = await vscode.window.showInformationMessage('No tasks file yet. Create .python-tools/tasks.json with example tasks?', 'Create', 'Cancel');
        if (ok !== 'Create') { return undefined; }
        await fs.promises.mkdir(path.dirname(file), { recursive: true });
        await fs.promises.writeFile(file, JSON.stringify({ tasks: { test: { command: '${python} -m pytest', description: 'Run the tests' }, lint: { command: '${python} -m ruff check .', description: 'Lint with Ruff' }, format: { command: '${python} -m ruff format .', description: 'Format with Ruff' }, run: { command: '${python} main.py', description: 'Run main.py' } } }, null, 2) + '\n', 'utf8');
        await vscode.window.showTextDocument(vscode.Uri.file(file));
        return { title: 'Task Runner', summary: 'Tasks file created', blocks: [notice('ok', 'Edit .python-tools/tasks.json, then run this tool again. ${python} is replaced by the active interpreter.')] };
      }
      let tasks: Record<string, { command: string; description?: string }> = {};
      try { tasks = JSON.parse(fs.readFileSync(file, 'utf8')).tasks || {}; } catch (e) { throw new Error('tasks.json is not valid JSON: ' + (e as Error).message); }
      const interp = await c.svc.py.require();
      const names = Object.keys(tasks);
      if (!names.length) { return { title: 'Task Runner', summary: 'No tasks', blocks: [notice('info', 'tasks.json has no tasks.')] }; }
      const pick = await vscode.window.showQuickPick(names.map((n) => ({ label: n, description: tasks[n].description, detail: tasks[n].command })), { title: 'Run task (command shown below each name)' });
      if (!pick) { return undefined; }
      const cmd = tasks[pick.label].command.replace(/\$\{python\}/g, `"${interp.cmd}"`);
      const term = vscode.window.terminals.find((t) => t.name === 'Python Tools: tasks') || vscode.window.createTerminal({ name: 'Python Tools: tasks', cwd: c.root });
      term.show();
      term.sendText(cmd);
      return { title: 'Task Runner', summary: `Started "${pick.label}"`, blocks: [notice('ok', `Sent to the terminal: ${cmd}`)] };
    },
  },
  {
    id: 'auto.batch', section: 'automation', title: 'Batch Script Runner', description: 'Run several scripts one after another and get a pass/fail table.',
    run: async (c) => {
      const files = await vscode.workspace.findFiles('**/*.py', '**/{node_modules,.venv,venv,env,site-packages,tests}/**', 300);
      const picks = await vscode.window.showQuickPick(files.map((f) => ({ label: vscode.workspace.asRelativePath(f), f })), { canPickMany: true, title: 'Scripts to run, in this order' });
      if (!picks || !picks.length) { return undefined; }
      const ok = await vscode.window.showWarningMessage(`Run ${picks.length} script(s) one after another (5 minute limit each)? They will really execute.`, { modal: true }, 'Run');
      if (ok !== 'Run') { return undefined; }
      const interp = await c.svc.py.require();
      const rows: Cell[][] = [];
      await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Running scripts...', cancellable: false }, async (p) => {
        for (const s of picks) {
          p.report({ message: s.label });
          const t0 = Date.now();
          const r = await exec(interp.cmd, [...interp.baseArgs, s.f.fsPath], { cwd: c.root || path.dirname(s.f.fsPath), timeoutMs: 300000 });
          const status = r.error === 'Timed out' ? 'timeout' : r.code === 0 ? 'ok' : 'failed';
          rows.push([s.label, status, r.code, ((Date.now() - t0) / 1000).toFixed(1), status === 'ok' ? '' : (tail(r.stderr || r.error || '', 1)).slice(0, 140)]);
        }
      });
      const failed = rows.filter((r) => r[1] !== 'ok').length;
      return { title: 'Batch Script Runner', summary: `${rows.length - failed} ok, ${failed} failed`, blocks: [{ t: 'table', columns: ['Script', 'Status', 'Exit code', 'Seconds', 'Last error line'], rows, links: rows.map((r) => ({ file: String(r[0]) })) }] };
    },
  },
  {
    id: 'auto.watch', section: 'automation', title: 'Folder Watcher', description: 'Watch files for changes and list what happened when you stop.',
    run: async (c) => {
      if (watcher) {
        const w = watcher; watcher = undefined;
        w.w.dispose(); w.status.dispose();
        return { title: 'Folder Watcher', summary: `${w.events.length} event(s) while watching ${w.glob}`, blocks: w.events.length ? [{ t: 'table', columns: ['Time', 'Event', 'File'], rows: w.events }] : [notice('info', 'No file changes were seen.')] };
      }
      if (!c.root) { throw new Error('Open a folder first.'); }
      const glob = await vscode.window.showInputBox({ title: 'What to watch (glob relative to the workspace)', value: '**/*.py', ignoreFocusOut: true });
      if (!glob) { return undefined; }
      const w = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(c.root, glob));
      const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 40);
      const events: Cell[][] = [];
      const add = (kind: string) => (u: vscode.Uri) => {
        const rel = vscode.workspace.asRelativePath(u);
        if (/(^|\/)(node_modules|\.git|__pycache__|\.venv|venv)\//.test(rel)) { return; }
        events.push([new Date().toLocaleTimeString(), kind, rel]);
        status.text = `$(eye) Watching: ${events.length} event(s)`;
        if (events.length > 2000) { events.shift(); }
      };
      w.onDidCreate(add('created')); w.onDidChange(add('changed')); w.onDidDelete(add('deleted'));
      status.text = '$(eye) Watching: 0 event(s)'; status.tooltip = `Python Tools is watching ${glob}. Run "Folder Watcher" again to stop.`; status.command = 'pythonTools.runTool'; status.show();
      watcher = { w, events, glob, status };
      c.svc.ext.subscriptions.push(w, status);
      return { title: 'Folder Watcher', summary: `Watching ${glob}`, blocks: [notice('ok', `Now watching ${glob}. Run "Folder Watcher" again to stop and see the events.`)] };
    },
  },
  {
    id: 'auto.organize', section: 'automation', title: 'File Organizer', description: 'Sort loose files in a folder into Images, Documents, Code, Archives... (preview, then undoable).',
    run: async (c) => { const f = await pickFolder(c, 'Organize this folder'); return f ? previewThenApply(c, 'File Organizer', ['organize', '--dir', f], f) : undefined; },
  },
  {
    id: 'auto.rename', section: 'automation', title: 'Bulk File Renamer', description: 'Rename many files by regex, case, snake_case or numbering (preview, then undoable).',
    run: async (c) => {
      const folder = await pickFolder(c, 'Rename files in this folder');
      if (!folder) { return undefined; }
      const mode = await vscode.window.showQuickPick([{ label: 'Regex replace', id: 'regex' }, { label: 'lowercase', id: 'lower' }, { label: 'UPPERCASE', id: 'upper' }, { label: 'Title Case', id: 'title' }, { label: 'snake_case', id: 'snake' }, { label: 'Numbered sequence', id: 'sequence' }], { title: 'Rename mode' });
      if (!mode) { return undefined; }
      const args = ['rename', '--dir', folder, '--mode', (mode as any).id];
      if ((mode as any).id === 'regex') {
        const pat = await vscode.window.showInputBox({ title: 'Regex pattern (Python)', prompt: 'Applied to the whole file name, for example: ^IMG_(\\d+)', ignoreFocusOut: true });
        if (!pat) { return undefined; }
        const rep = await vscode.window.showInputBox({ title: 'Replacement', prompt: 'Use \\1 for groups. May be empty to delete the match.', ignoreFocusOut: true });
        if (rep === undefined) { return undefined; }
        args.push('--pattern', pat, '--repl', rep);
      } else if ((mode as any).id === 'sequence') {
        const pre = await vscode.window.showInputBox({ title: 'Prefix', value: 'file_', ignoreFocusOut: true });
        if (pre === undefined) { return undefined; }
        args.push('--prefix', pre);
      }
      const glob = await vscode.window.showInputBox({ title: 'Only files matching (optional)', prompt: 'For example *.jpg. Leave empty for all files.', ignoreFocusOut: true });
      if (glob === undefined) { return undefined; }
      if (glob) { args.push('--glob', glob); }
      return previewThenApply(c, 'Bulk File Renamer', args, folder);
    },
  },
  {
    id: 'auto.undo', section: 'automation', title: 'Undo File Operation', description: 'Undo a File Organizer or Bulk Renamer run from its undo file.',
    run: async (c) => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const dir = path.join(c.root, '.python-tools', 'undo');
      let files: string[] = [];
      try { files = (await fs.promises.readdir(dir)).filter((f) => f.endsWith('.json')).sort().reverse(); } catch { /* none */ }
      if (!files.length) { return { title: 'Undo File Operation', summary: 'Nothing to undo', blocks: [notice('info', 'No undo files found. They are created when you apply the File Organizer or Bulk Renamer.')] }; }
      const pick = await vscode.window.showQuickPick(files, { title: 'Operation to undo' });
      if (!pick) { return undefined; }
      const ok = await vscode.window.showWarningMessage(`Move the files back as recorded in ${pick}?`, { modal: true }, 'Undo');
      if (ok !== 'Undo') { return undefined; }
      return toResult(await c.svc.py.helper(c, 'pt_automation.py', 'undo', ['--manifest', path.join(dir, pick)]));
    },
  },
  {
    id: 'auto.logs', section: 'automation', title: 'Log File Analyzer', description: 'Count errors and warnings, find repeated messages, tracebacks and busy hours in a log file.',
    run: async (c) => {
      const found = await vscode.workspace.findFiles('**/*.{log,txt,out}', '**/{node_modules,.venv,venv,env,.git}/**', 100);
      const items: (vscode.QuickPickItem & { f?: string })[] = [{ label: '$(folder-opened) Browse...' }, ...found.map((u) => ({ label: vscode.workspace.asRelativePath(u), f: u.fsPath }))];
      const pick = await vscode.window.showQuickPick(items, { title: 'Log file' });
      if (!pick) { return undefined; }
      let file = pick.f;
      if (!file) { const r = await vscode.window.showOpenDialog({ canSelectMany: false, defaultUri: c.root ? vscode.Uri.file(c.root) : undefined }); if (!r) { return undefined; } file = r[0].fsPath; }
      return toResult(await c.svc.py.helper(c, 'pt_automation.py', 'logs', ['--file', file], { needsRoot: false, timeoutMs: 300000 }));
    },
  },
];
