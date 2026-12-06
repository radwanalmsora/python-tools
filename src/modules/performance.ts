import * as vscode from 'vscode';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { splitArgs } from '../core/util';
import { helperTool, toResult } from './factory';

async function pickScript(c: ToolContext): Promise<string | undefined> {
  const ed = vscode.window.activeTextEditor;
  if (ed && ed.document.languageId === 'python' && ed.document.uri.scheme === 'file') {
    if (ed.document.isDirty) { await ed.document.save(); }
    return ed.document.uri.fsPath;
  }
  const files = await vscode.workspace.findFiles('**/*.py', '**/{node_modules,.venv,venv,env,site-packages}/**', 300);
  if (!files.length) { throw new Error('No Python files found in the workspace.'); }
  const pick = await vscode.window.showQuickPick(files.map((f) => ({ label: vscode.workspace.asRelativePath(f), f })), { title: 'Script to measure' });
  return pick ? pick.f.fsPath : undefined;
}

async function prepare(c: ToolContext, verb: string): Promise<{ script: string; args: string[] } | undefined> {
  const script = await pickScript(c);
  if (!script) { return undefined; }
  const a = await vscode.window.showInputBox({ title: 'Command-line arguments (optional)', prompt: 'Passed to the script. Leave empty for none.', ignoreFocusOut: true });
  if (a === undefined) { return undefined; }
  const ok = await vscode.window.showWarningMessage(`${verb} ${vscode.workspace.asRelativePath(script)}? The script will actually execute with your interpreter.`, { modal: true }, 'Run');
  return ok === 'Run' ? { script, args: splitArgs(a) } : undefined;
}

function runtimeTool(id: string, title: string, description: string, command: string, verb: string, extraArgs: string[] = []): ToolDef {
  return {
    id, section: 'performance', title, description,
    run: async (c) => {
      const p = await prepare(c, verb);
      if (!p) { return undefined; }
      const o = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `${title}...` }, () => c.svc.py.helper(c, 'pt_perf.py', command, ['--script', p.script, ...extraArgs, ...(p.args.length ? ['--', ...p.args] : [])], { timeoutMs: 900000 }));
      return toResult(o);
    },
  };
}

interface Baseline { samples: number[]; mean: number; stdev: number; ts: number }

export const performanceTools: ToolDef[] = [
  runtimeTool('perf.profile', 'CPU Profiler', 'Run a script under cProfile and rank functions by own time (flags bottlenecks).', 'profile', 'Profile'),
  runtimeTool('perf.memory', 'Memory Profiler', 'Run a script under tracemalloc: peak memory and top allocation lines.', 'memory', 'Measure memory of'),
  runtimeTool('perf.time', 'Execution Time Analyzer', 'Run a script several times and report min, mean, max and spread.', 'time', 'Time', ['--runs', '5']),
  {
    id: 'perf.benchmark', section: 'performance', title: 'Performance Benchmark', description: 'Save a baseline, change your code, then compare: is it really faster?',
    run: async (c): Promise<ToolResult | undefined> => {
      const mode = await vscode.window.showQuickPick([{ label: 'Save baseline', description: 'Measure now and remember it (before your change)', id: 'save' }, { label: 'Compare with baseline', description: 'Measure now and compare (after your change)', id: 'cmp' }], { title: 'Benchmark' });
      if (!mode) { return undefined; }
      const p = await prepare(c, 'Benchmark');
      if (!p) { return undefined; }
      const key = 'pt.bench.' + vscode.workspace.asRelativePath(p.script) + '|' + p.args.join(' ');
      const o = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Benchmarking...' }, () => c.svc.py.helper(c, 'pt_perf.py', 'time', ['--script', p.script, '--runs', '7', ...(p.args.length ? ['--', ...p.args] : [])], { timeoutMs: 1800000 }));
      const cur: Baseline = { samples: o.samples as number[], mean: o.mean as number, stdev: o.stdev as number, ts: Date.now() };
      const store = c.svc.ext.workspaceState;
      if ((mode as any).id === 'save') {
        await store.update(key, cur);
        return { title: 'Performance Benchmark', summary: `Baseline saved: ${cur.mean.toFixed(3)}s`, blocks: [notice('ok', `Baseline saved (mean ${cur.mean.toFixed(3)}s over ${cur.samples.length} runs). Change your code, then run "Compare with baseline".`)] };
      }
      const base = store.get<Baseline>(key);
      if (!base) { return { title: 'Performance Benchmark', summary: 'No baseline', blocks: [notice('warn', 'No baseline exists for this script and arguments. Run "Save baseline" first.')] }; }
      const diff = cur.mean - base.mean;
      const pct = (diff / base.mean) * 100;
      const se = Math.sqrt((base.stdev ** 2) / base.samples.length + (cur.stdev ** 2) / cur.samples.length);
      const significant = Math.abs(diff) > 2 * se;
      const verdict = !significant ? 'No reliable difference (within noise)' : diff < 0 ? `Faster by ${Math.abs(pct).toFixed(1)}%` : `Slower by ${pct.toFixed(1)}%`;
      return {
        title: 'Performance Benchmark', summary: verdict,
        blocks: [
          { t: 'stats', items: [{ label: 'Baseline mean', value: `${base.mean.toFixed(3)}s` }, { label: 'Now mean', value: `${cur.mean.toFixed(3)}s` }, { label: 'Change', value: `${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%`, tone: !significant ? 'info' : diff < 0 ? 'ok' : 'bad' }] },
          notice(!significant ? 'info' : diff < 0 ? 'ok' : 'warn', verdict + '. Difference is judged against run-to-run spread (about 95% confidence). Other programs running at the same time can distort results.'),
        ],
      };
    },
  },
  helperTool('performance', 'perf.static', 'Optimization Suggestions', 'Static hints: nested loops, regex or queries inside loops, string building.', 'pt_analyzer.py', 'perf'),
  helperTool('performance', 'perf.async', 'Async Performance Analyzer', 'Blocking calls inside async functions and sequential awaits.', 'pt_analyzer.py', 'async'),
];
