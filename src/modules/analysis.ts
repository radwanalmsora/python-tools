import * as vscode from 'vscode';
import { ToolDef, ToolResult, ToolContext, notice } from '../core/types';
import { HelperOutput } from '../core/python';
import { request } from '../core/http';
import { resultToMarkdown } from '../core/util';
import * as path from 'path';
import * as fs from 'fs';

function toResult(o: HelperOutput): ToolResult {
  return { title: o.title, summary: o.summary, blocks: o.blocks, metrics: (o as any).metrics };
}

function analyzer(id: string, title: string, description: string, command: string, extra: string[] = []): ToolDef {
  return {
    id, section: 'intelligence', title, description,
    run: async (c) => toResult(await c.svc.py.helper(c, 'pt_analyzer.py', command, extra)),
  };
}

function security(id: string, title: string, description: string, command: string, extra: string[] = []): ToolDef {
  return {
    id, section: 'security', title, description,
    run: async (c) => {
      const o = await c.svc.py.helper(c, 'pt_security.py', command, ['--title', title, ...extra]);
      return toResult(o);
    },
  };
}

async function typeCheck(c: ToolContext): Promise<ToolResult> {
  const root = c.root;
  if (!root) { throw new Error('Open a folder first.'); }
  const r = await c.svc.py.run(['-m', 'mypy', '--no-color-output', '--no-error-summary', '--ignore-missing-imports', '--show-column-numbers',
    '--exclude', '(^|/)(\\.venv|venv|env|node_modules|build|dist|\\.git)(/|$)', '.'], { cwd: root, timeoutMs: 600000 });
  if (/No module named mypy/i.test(r.stderr + r.stdout)) {
    return {
      title: 'Type Checker', summary: 'mypy is not installed in the active interpreter',
      blocks: [notice('warn', 'This tool uses mypy. Install it into the active environment to enable type checking.')],
      after: async () => {
        const pick = await vscode.window.showInformationMessage('Install mypy into the active environment?', 'Install', 'Cancel');
        if (pick === 'Install') {
          await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Installing mypy...' }, async () => {
            const i = await c.svc.py.pip(['install', 'mypy']);
            if (i.code === 0) { vscode.window.showInformationMessage('mypy installed. Run Type Checker again.'); }
            else { vscode.window.showErrorMessage('mypy installation failed. See the Python Tools output channel.'); c.svc.log.error(i.stderr || i.error || ''); }
          });
        }
      },
    };
  }
  const rows: (string | number)[][] = [];
  const links: { file: string; line: number }[] = [];
  for (const line of r.stdout.split(/\r?\n/)) {
    const m = /^(.+?):(\d+)(?::(\d+))?: (error|warning|note): (.*)$/.exec(line);
    if (m && m[4] !== 'note') {
      const rel = path.isAbsolute(m[1]) ? path.relative(root, m[1]) : m[1];
      rows.push([m[4], m[5], rel.replace(/\\/g, '/'), Number(m[2])]);
      links.push({ file: rel.replace(/\\/g, '/'), line: Number(m[2]) });
    }
  }
  if (!rows.length) { return { title: 'Type Checker', summary: 'No type errors', blocks: [notice('ok', 'mypy reported no problems.')] }; }
  return { title: 'Type Checker', summary: `${rows.length} issue(s) reported by mypy`, blocks: [{ t: 'table', columns: ['Level', 'Message', 'File', 'Line'], rows: rows.slice(0, 1500), links: links.slice(0, 1500) }] };
}

async function vulnerabilityScan(c: ToolContext): Promise<ToolResult | undefined> {
  const list = await c.svc.py.helper(c, 'pt_packages.py', 'list', [], { needsRoot: false });
  const table = list.blocks.find((b) => b.t === 'table');
  const pkgs = table && table.t === 'table' ? table.rows.map((r) => ({ name: String(r[0]), version: String(r[1]) })) : [];
  if (!pkgs.length) { return { title: 'Package Vulnerability Scanner', summary: 'No packages installed', blocks: [notice('info', 'The active environment has no installed packages.')] }; }
  const ok = await vscode.window.showWarningMessage(
    `Send ${pkgs.length} package names and versions to the public OSV database (api.osv.dev) to check for known vulnerabilities? No source code or file paths are sent.`,
    { modal: true }, 'Send and scan');
  if (ok !== 'Send and scan') { return undefined; }

  const hits: { pkg: { name: string; version: string }; ids: string[] }[] = [];
  for (let i = 0; i < pkgs.length; i += 500) {
    const chunk = pkgs.slice(i, i + 500);
    const res = await request('https://api.osv.dev/v1/querybatch', { body: { queries: chunk.map((p) => ({ package: { name: p.name, ecosystem: 'PyPI' }, version: p.version })) } });
    if (res.status !== 200 || !res.json) { throw new Error(`OSV returned HTTP ${res.status}. Check your network connection.`); }
    (res.json.results || []).forEach((r: any, idx: number) => {
      if (r && r.vulns && r.vulns.length) { hits.push({ pkg: chunk[idx], ids: r.vulns.map((v: any) => v.id) }); }
    });
  }
  if (!hits.length) { return { title: 'Package Vulnerability Scanner', summary: `${pkgs.length} packages checked, none with known vulnerabilities`, blocks: [notice('ok', 'OSV reports no known vulnerabilities for the installed versions.')] }; }

  const ids = Array.from(new Set(hits.flatMap((h) => h.ids))).slice(0, 120);
  const details = new Map<string, any>();
  for (let i = 0; i < ids.length; i += 8) {
    await Promise.all(ids.slice(i, i + 8).map(async (id) => {
      try { const r = await request(`https://api.osv.dev/v1/vulns/${encodeURIComponent(id)}`); if (r.json) { details.set(id, r.json); } } catch { /* keep going */ }
    }));
  }
  const sevMap = (v: any): string => {
    const s = String(v?.database_specific?.severity || '').toLowerCase();
    if (s === 'moderate') { return 'medium'; }
    return ['critical', 'high', 'medium', 'low'].includes(s) ? s : 'medium';
  };
  const rows: (string | number)[][] = [];
  for (const h of hits) {
    for (const id of h.ids) {
      const d = details.get(id);
      let fixed = '';
      for (const a of d?.affected || []) {
        if (String(a.package?.name || '').toLowerCase().replace(/[-_.]+/g, '-') !== h.pkg.name.toLowerCase().replace(/[-_.]+/g, '-')) { continue; }
        for (const rg of a.ranges || []) { for (const ev of rg.events || []) { if (ev.fixed) { fixed = ev.fixed; } } }
      }
      rows.push([sevMap(d), h.pkg.name, h.pkg.version, id, (d?.summary || 'See advisory').slice(0, 110), fixed || 'unknown']);
    }
  }
  const order: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
  rows.sort((a, b) => order[String(a[0])] - order[String(b[0])]);
  return {
    title: 'Package Vulnerability Scanner', summary: `${rows.length} advisory match(es) in ${hits.length} package(s)`,
    blocks: [{ t: 'table', columns: ['Severity', 'Package', 'Installed', 'Advisory', 'Summary', 'Fixed in'], rows }, notice('info', 'Source: OSV.dev. Upgrade to the fixed version where one is listed, then re-run the scan.')],
  };
}

async function securityReport(c: ToolContext): Promise<ToolResult | undefined> {
  const root = c.root;
  if (!root) { throw new Error('Open a folder first.'); }
  const o = await c.svc.py.helper(c, 'pt_security.py', 'audit', ['--title', 'Security Report']);
  const res = toResult(o);
  const dir = path.join(root, '.python-tools');
  await fs.promises.mkdir(dir, { recursive: true });
  const file = path.join(dir, 'security-report.md');
  await fs.promises.writeFile(file, resultToMarkdown(res), 'utf8');
  res.blocks.unshift(notice('ok', 'Report saved to .python-tools/security-report.md'));
  res.after = async () => { await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(vscode.Uri.file(file)), { preview: false }); };
  return res;
}

export const intelligenceTools: ToolDef[] = [
  { id: 'intel.health', section: 'intelligence', title: 'Code Health Report', description: 'Scores, metrics and prioritized fixes for the whole project.', run: async (c) => toResult(await c.svc.py.helper(c, 'pt_analyzer.py', 'health')) },
  analyzer('intel.analyzer', 'Code Analyzer', 'Lines, functions, classes and complexity for every file.', 'analyze'),
  analyzer('intel.complexity', 'Complexity Analyzer', 'Cyclomatic complexity per function, graded A to F.', 'complexity'),
  analyzer('intel.unusedImports', 'Unused Imports Detector', 'Imports that are never used.', 'unused-imports'),
  analyzer('intel.deadCode', 'Dead Code Detector', 'Unreferenced functions and classes, unreachable statements.', 'dead-code'),
  analyzer('intel.duplicates', 'Duplicate Code Finder', 'Duplicated functions and code blocks.', 'duplicates'),
  analyzer('intel.smells', 'Code Smell Detector', 'Long functions, deep nesting, bare except, mutable defaults.', 'smells'),
  analyzer('intel.variables', 'Variable Inspector', 'Unused local variables and shadowed builtins.', 'variables'),
  analyzer('intel.functions', 'Function Analyzer', 'Every function with parameters, size and complexity.', 'functions'),
  analyzer('intel.classes', 'Class Analyzer', 'Classes with bases, methods and size.', 'classes'),
  analyzer('intel.dependencies', 'Dependency Analyzer', 'Standard library and third-party modules your code imports.', 'dependencies'),
  analyzer('intel.importMap', 'Import Mapper', 'Which module imports which, with a Mermaid diagram.', 'import-map'),
  analyzer('intel.circular', 'Circular Import Detector', 'Import cycles between your modules.', 'circular'),
  { id: 'intel.types', section: 'intelligence', title: 'Type Checker', description: 'Runs mypy and lists type errors.', run: async (c) => typeCheck(c) },
];

export const securityTools: ToolDef[] = [
  security('sec.audit', 'Security Audit', 'Full scan with severity levels, files, lines and fixes.', 'audit'),
  security('sec.secrets', 'Hardcoded Secrets Detector', 'API keys, tokens, passwords and private keys in code and config.', 'secrets'),
  security('sec.apiKeys', 'API Key Detector', 'Provider API keys (AWS, GitHub, Stripe, OpenAI, Google...).', 'secrets', ['--rule-prefix', 'api-key', '--title', 'API Key Detector']),
  security('sec.passwords', 'Password Exposure Detector', 'Passwords written into code or connection strings.', 'secrets', ['--rule-prefix', 'password', '--title', 'Password Exposure Detector']),
  security('sec.insecure', 'Insecure Function Detector', 'eval, exec, os.system, shell=True, tempfile.mktemp and similar.', 'insecure'),
  security('sec.injection', 'Injection Pattern Detector', 'SQL and command injection patterns.', 'injection'),
  security('sec.deserialization', 'Unsafe Deserialization Detector', 'pickle, yaml.load, marshal and similar.', 'deserialization'),
  security('sec.crypto', 'Insecure Cryptography Checker', 'Weak hashes and ciphers, ECB mode, predictable random values.', 'crypto'),
  security('sec.tls', 'SSL/TLS Configuration Checker', 'Disabled certificate checks and weak protocols.', 'tls'),
  security('sec.config', 'Security Configuration Checker', 'Debug mode, open hosts, CORS, cookies, permissive chmod.', 'config'),
  security('sec.sensitive', 'Sensitive Data Detector', 'Private keys, card numbers and unignored environment files.', 'sensitive'),
  security('sec.permissions', 'Permission Analyzer', 'World-writable files and key files in the workspace.', 'permissions'),
  { id: 'sec.vulns', section: 'security', title: 'Package Vulnerability Scanner', description: 'Checks installed packages against the OSV database (asks before sending data).', run: async (c) => vulnerabilityScan(c) },
  { id: 'sec.report', section: 'security', title: 'Security Report Generator', description: 'Runs the audit and saves a Markdown report in .python-tools.', run: async (c) => securityReport(c) },
];
