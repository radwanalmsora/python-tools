import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { execFile } from 'child_process';
import { Logger } from './logger';
import { Block, ToolContext } from './types';

export interface Interp { cmd: string; baseArgs: string[]; label: string; version: string }
export interface ExecResult { code: number; stdout: string; stderr: string; error?: string }
export interface HelperOutput { ok: boolean; error?: string; title: string; summary?: string; blocks: Block[]; [k: string]: any }

const IS_WIN = process.platform === 'win32';

export function venvPython(dir: string): string {
  return IS_WIN ? path.join(dir, 'Scripts', 'python.exe') : path.join(dir, 'bin', 'python');
}

export function exec(cmd: string, args: string[], opts: { cwd?: string; timeoutMs?: number; input?: string } = {}): Promise<ExecResult> {
  return new Promise((resolve) => {
    const child = execFile(
      cmd, args,
      { cwd: opts.cwd, timeout: opts.timeoutMs ?? 120000, maxBuffer: 64 * 1024 * 1024, windowsHide: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1', PIP_DISABLE_PIP_VERSION_CHECK: '1' } },
      (err, stdout, stderr) => {
        if (err) {
          const e = err as NodeJS.ErrnoException & { killed?: boolean };
          const code = typeof e.code === 'number' ? e.code : -1;
          const msg = e.killed ? 'Timed out' : e.code === 'ENOENT' ? `Command not found: ${cmd}` : e.message;
          resolve({ code, stdout: String(stdout || ''), stderr: String(stderr || ''), error: msg });
        } else {
          resolve({ code: 0, stdout: String(stdout), stderr: String(stderr) });
        }
      }
    );
    if (opts.input !== undefined && child.stdin) { child.stdin.end(opts.input); }
  });
}

export class PythonService {
  private cache = new Map<string, Interp>();
  constructor(private ext: vscode.ExtensionContext, private log: Logger) {}

  extensionPath(...p: string[]): string { return path.join(this.ext.extensionPath, ...p); }
  workspaceRoot(): string | undefined { return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath; }
  invalidate(): void { this.cache.clear(); }

  configuredPath(): string {
    const raw = (vscode.workspace.getConfiguration('pythonTools').get<string>('pythonPath') || '').trim();
    return raw.replace('${workspaceFolder}', this.workspaceRoot() || '');
  }

  excludeArg(): string {
    return (vscode.workspace.getConfiguration('pythonTools').get<string[]>('excludeDirs') || []).join(',');
  }

  async probe(cmd: string, baseArgs: string[] = [], label?: string): Promise<Interp | undefined> {
    const r = await exec(cmd, [...baseArgs, '--version'], { timeoutMs: 8000 });
    const m = /Python\s+(\d+\.\d+\.\d+\S*)/.exec(r.stdout + ' ' + r.stderr);
    if (r.code !== 0 || !m) { return undefined; }
    return { cmd, baseArgs, label: label || cmd, version: m[1] };
  }

  async resolve(): Promise<Interp | undefined> {
    const root = this.workspaceRoot() || '';
    const configured = this.configuredPath();
    const key = `${root}|${configured}`;
    const hit = this.cache.get(key);
    if (hit) { return hit; }
    let found: Interp | undefined;
    if (configured) {
      found = await this.probe(configured, [], configured);
      if (!found) { this.log.error(`Configured interpreter is not usable: ${configured}`); }
    }
    if (!found && root) {
      for (const d of ['.venv', 'venv', 'env', '.env']) {
        const p = venvPython(path.join(root, d));
        if (fs.existsSync(p)) { found = await this.probe(p, [], p); if (found) { break; } }
      }
    }
    if (!found) {
      const candidates: [string, string[]][] = IS_WIN ? [['py', ['-3']], ['python', []], ['python3', []]] : [['python3', []], ['python', []]];
      for (const [c, a] of candidates) { found = await this.probe(c, a, [c, ...a].join(' ')); if (found) { break; } }
    }
    if (found) { this.cache.set(key, found); }
    return found;
  }

  async require(): Promise<Interp> {
    const i = await this.resolve();
    if (!i) {
      throw new Error('No Python interpreter found. Install Python 3.8 or newer, or set "pythonTools.pythonPath" (Python Tools: Select Interpreter).');
    }
    const [maj, min] = i.version.split('.').map((x) => parseInt(x, 10));
    if (maj < 3 || (maj === 3 && min < 8)) {
      throw new Error(`Python ${i.version} is too old. Python Tools needs Python 3.8 or newer. Use "Select Interpreter".`);
    }
    return i;
  }

  async run(args: string[], opts: { cwd?: string; timeoutMs?: number; interp?: Interp } = {}): Promise<ExecResult> {
    const i = opts.interp || (await this.require());
    this.log.info(`$ ${i.cmd} ${[...i.baseArgs, ...args].join(' ')}`);
    return exec(i.cmd, [...i.baseArgs, ...args], { cwd: opts.cwd || this.workspaceRoot(), timeoutMs: opts.timeoutMs });
  }

  async pip(args: string[], opts: { timeoutMs?: number; interp?: Interp } = {}): Promise<ExecResult> {
    return this.run(['-m', 'pip', '--disable-pip-version-check', ...args], { timeoutMs: opts.timeoutMs ?? 600000, interp: opts.interp });
  }

  async isVirtual(interp?: Interp): Promise<boolean> {
    const r = await this.run(['-c', "import sys;print(int(sys.prefix!=getattr(sys,'base_prefix',sys.prefix)))"], { interp, timeoutMs: 10000 });
    return r.stdout.trim() === '1';
  }

  /** Runs one of the bundled helper scripts and parses its JSON output. */
  async helper(c: ToolContext | undefined, script: string, command: string, extra: string[] = [], opts: { needsRoot?: boolean; interp?: Interp; timeoutMs?: number } = {}): Promise<HelperOutput> {
    const root = c?.root ?? this.workspaceRoot();
    if (opts.needsRoot !== false && !root) { throw new Error('Open a folder or workspace first. This tool analyzes the files in your workspace.'); }
    const args = [this.extensionPath('python', script), command, '--root', root || '.'];
    const exclude = this.excludeArg();
    if (exclude) { args.push('--exclude', exclude); }
    args.push(...extra);
    const r = await this.run(args, { cwd: root, timeoutMs: opts.timeoutMs ?? 300000, interp: opts.interp });
    const start = r.stdout.indexOf('{');
    if (start < 0) {
      throw new Error((r.stderr || r.error || 'The helper script produced no output.').trim().split('\n').slice(-6).join('\n'));
    }
    let out: HelperOutput;
    try { out = JSON.parse(r.stdout.slice(start)); } catch { throw new Error('The helper script returned invalid output:\n' + (r.stderr || r.stdout).slice(0, 500)); }
    if (!out.ok) { throw new Error(out.error || 'The helper script failed.'); }
    return out;
  }
}
