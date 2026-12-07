import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, Cell, notice } from '../core/types';
import { request } from '../core/http';
import { offerSave } from '../core/util';
import { createProject } from './generator';
import { helperTool, generatorTool, toResult } from './factory';
import { pickFile, textSource } from './pickers';

function parseHeaders(s: string): Record<string, string> {
  const t = s.trim();
  if (!t) { return {}; }
  if (t.startsWith('{')) { return JSON.parse(t); }
  const out: Record<string, string> = {};
  for (const part of t.split(';')) { const i = part.indexOf(':'); if (i > 0) { out[part.slice(0, i).trim()] = part.slice(i + 1).trim(); } }
  return out;
}

async function httpTester(c: ToolContext): Promise<ToolResult | undefined> {
  const last = c.svc.state.wsGet<{ method: string; url: string; headers: string }>('pt.http.last', { method: 'GET', url: 'http://localhost:8000/', headers: '' });
  const method = await vscode.window.showQuickPick(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'].map((m) => ({ label: m, picked: m === last.method })), { title: 'HTTP method' });
  if (!method) { return undefined; }
  const url = await vscode.window.showInputBox({ title: 'URL', value: last.url, ignoreFocusOut: true, validateInput: (v) => (/^https?:\/\/\S+$/i.test(v) ? undefined : 'Enter a full http:// or https:// URL') });
  if (!url) { return undefined; }
  const hs = await vscode.window.showInputBox({ title: 'Headers (optional)', prompt: 'Format: Name: value; Other: value   (or a JSON object)', value: last.headers, ignoreFocusOut: true });
  if (hs === undefined) { return undefined; }
  let headers: Record<string, string>;
  try { headers = parseHeaders(hs); } catch { throw new Error('Headers are not valid JSON.'); }
  let body: string | undefined;
  if (['POST', 'PUT', 'PATCH'].includes(method.label)) {
    body = await vscode.window.showInputBox({ title: 'Request body (JSON or text, optional)', prompt: 'Tip: select a JSON body in the editor first to prefill it', value: (vscode.window.activeTextEditor && !vscode.window.activeTextEditor.selection.isEmpty) ? vscode.window.activeTextEditor.document.getText(vscode.window.activeTextEditor.selection).replace(/\s+/g, ' ') : '', ignoreFocusOut: true });
    if (body === undefined) { return undefined; }
  }
  await c.svc.state.wsSet('pt.http.last', { method: method.label, url, headers: hs });
  let r;
  try { r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `${method.label} ${url}` }, () => request(url, { method: method.label, headers, rawBody: body ? body : undefined, timeoutMs: 30000 })); }
  catch (e) { return { title: 'API Request Tester', summary: 'Request failed', blocks: [notice('bad', `The request failed: ${(e as Error).message}`), notice('info', 'Check that the server is running, the URL and port are right, and (for https) that the certificate is valid.')] }; }
  const ct = String(r.headers['content-type'] || '');
  const pretty = r.json !== undefined ? JSON.stringify(r.json, null, 2) : r.text;
  const hrows: Cell[][] = Object.entries(r.headers).map(([k, v]) => [k, Array.isArray(v) ? v.join(' | ') : String(v ?? '')]);
  return {
    title: 'API Request Tester', summary: `${r.status} in ${r.ms} ms`,
    blocks: [
      { t: 'stats', items: [{ label: 'Status', value: r.status, tone: r.status < 300 ? 'ok' : r.status < 400 ? 'info' : r.status < 500 ? 'warn' : 'bad' }, { label: 'Time', value: `${r.ms} ms` }, { label: 'Size', value: `${r.text.length} chars` }, { label: 'Type', value: ct.split(';')[0] || '-' }] },
      { t: 'table', columns: ['Response header', 'Value'], rows: hrows },
      { t: 'text', text: (r.truncated ? '[truncated at 5 MB]\n' : '') + (pretty.slice(0, 100000) || '(empty body)') },
    ],
  };
}

async function headerAnalyzer(c: ToolContext): Promise<ToolResult | undefined> {
  const url = await vscode.window.showInputBox({ title: 'URL to analyze', value: 'https://', ignoreFocusOut: true, validateInput: (v) => (/^https?:\/\/[^\s/]+/i.test(v) ? undefined : 'Enter a full http:// or https:// URL') });
  if (!url) { return undefined; }
  let r;
  try { r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Fetching headers...' }, () => request(url, { headers: { Accept: '*/*' }, timeoutMs: 20000 })); }
  catch (e) { return { title: 'HTTP Header Analyzer', summary: 'Request failed', blocks: [notice('bad', (e as Error).message)] }; }
  const h: Record<string, string> = {};
  for (const [k, v] of Object.entries(r.headers)) { h[k.toLowerCase()] = Array.isArray(v) ? v.join(', ') : String(v ?? ''); }
  const rows: Cell[][] = [];
  const add = (name: string, ok: 'ok' | 'warn' | 'bad' | 'info', detail: string) => rows.push([name, ok, detail]);
  const https = /^https:/i.test(url);
  if (https) {
    const m = /max-age=(\d+)/i.exec(h['strict-transport-security'] || '');
    if (!h['strict-transport-security']) { add('Strict-Transport-Security', 'bad', 'Missing: browsers may use plain HTTP first. Add max-age=31536000; includeSubDomains.'); }
    else if (m && Number(m[1]) < 15552000) { add('Strict-Transport-Security', 'warn', `max-age=${m[1]} is under 180 days.`); }
    else { add('Strict-Transport-Security', 'ok', h['strict-transport-security']); }
  } else { add('HTTPS', 'bad', 'The URL uses plain HTTP: traffic can be read and modified.'); }
  const csp = h['content-security-policy'];
  if (!csp) { add('Content-Security-Policy', 'warn', 'Missing: no browser-enforced limit on scripts and resources.'); }
  else if (/unsafe-inline|unsafe-eval/.test(csp) || /default-src\s+\*/.test(csp)) { add('Content-Security-Policy', 'warn', 'Present but weak (unsafe-inline, unsafe-eval or wildcard).'); }
  else { add('Content-Security-Policy', 'ok', csp.slice(0, 120)); }
  add('X-Content-Type-Options', h['x-content-type-options'] === 'nosniff' ? 'ok' : 'warn', h['x-content-type-options'] || 'Missing: add "nosniff".');
  add('Clickjacking protection', h['x-frame-options'] || /frame-ancestors/.test(csp || '') ? 'ok' : 'warn', h['x-frame-options'] || (/frame-ancestors/.test(csp || '') ? 'frame-ancestors in CSP' : 'Missing X-Frame-Options or CSP frame-ancestors.'));
  add('Referrer-Policy', h['referrer-policy'] ? 'ok' : 'info', h['referrer-policy'] || 'Not set (browser default applies).');
  add('Permissions-Policy', h['permissions-policy'] ? 'ok' : 'info', h['permissions-policy'] ? h['permissions-policy'].slice(0, 100) : 'Not set.');
  if (h['server'] && /\d/.test(h['server'])) { add('Server', 'info', `Reveals version: ${h['server']}`); }
  if (h['x-powered-by']) { add('X-Powered-By', 'info', `Reveals technology: ${h['x-powered-by']}`); }
  if (h['access-control-allow-origin'] === '*' && /true/i.test(h['access-control-allow-credentials'] || '')) { add('CORS', 'bad', 'Allow-Origin * together with credentials.'); }
  const cookies = Array.isArray(r.headers['set-cookie']) ? (r.headers['set-cookie'] as string[]) : [];
  cookies.forEach((ck) => {
    const name = ck.split('=')[0];
    const miss = [https && !/;\s*secure/i.test(ck) ? 'Secure' : '', !/;\s*httponly/i.test(ck) ? 'HttpOnly' : '', !/;\s*samesite/i.test(ck) ? 'SameSite' : ''].filter(Boolean);
    add(`Cookie ${name}`, miss.length ? 'warn' : 'ok', miss.length ? `Missing flags: ${miss.join(', ')}` : 'Secure, HttpOnly and SameSite set');
  });
  const bad = rows.filter((x) => x[1] === 'bad').length, warn = rows.filter((x) => x[1] === 'warn').length;
  const grade = bad ? (bad > 1 ? 'D' : 'C') : warn > 3 ? 'C' : warn > 1 ? 'B' : warn ? 'B+' : 'A';
  return { title: 'HTTP Header Analyzer', summary: `Grade ${grade}: ${bad} serious, ${warn} warning(s) (HTTP ${r.status})`, blocks: [{ t: 'stats', items: [{ label: 'Grade', value: grade, tone: bad ? 'bad' : warn > 1 ? 'warn' : 'ok' }, { label: 'HTTP status', value: r.status }] }, { t: 'table', columns: ['Header', 'Status', 'Details'], rows }, notice('info', 'Checks the response headers of this one URL. Other pages may differ.')] };
}

async function urlParser(): Promise<ToolResult | undefined> {
  let text = (await textSource()).trim().split(/\s+/)[0];
  if (!text) { text = (await vscode.window.showInputBox({ title: 'URL to parse', ignoreFocusOut: true })) || ''; }
  if (!text) { return undefined; }
  let u: URL;
  try { u = new URL(text); } catch { return { title: 'URL Parser', summary: 'Invalid URL', blocks: [notice('bad', `"${text.slice(0, 80)}" is not a valid absolute URL (include the scheme, e.g. https://).`)] }; }
  const q: Cell[][] = []; u.searchParams.forEach((v, k) => q.push([k, v]));
  return { title: 'URL Parser', summary: `${u.protocol}//${u.host}${u.pathname}`, blocks: [{ t: 'kv', items: [['Scheme', u.protocol.replace(':', '')], ['Host', u.hostname], ['Port', u.port || '(default)'], ['Username', u.username || '-'], ['Path', u.pathname], ['Path (decoded)', decodeURIComponent(u.pathname)], ['Fragment', u.hash.replace('#', '') || '-']] }, q.length ? { t: 'table', columns: ['Query parameter', 'Value'], rows: q } : notice('info', 'No query parameters.')] };
}

export const webTools: ToolDef[] = [
  { id: 'web.flask', section: 'web', title: 'Flask Project Creator', description: 'Create a Flask project with factory pattern, template and tests.', run: (c) => createProject(c, 'flask') },
  { id: 'web.fastapi', section: 'web', title: 'FastAPI Project Creator', description: 'Create a FastAPI project with CRUD endpoints and tests.', run: (c) => createProject(c, 'fastapi') },
  { id: 'web.django', section: 'web', title: 'Django Project Creator', description: 'Create a Django project with django-admin (installs Django if you agree).', run: (c) => createProject(c, 'django') },
  helperTool('web', 'web.routes', 'Route Inspector', 'Every Flask, FastAPI and Django route with method, path and handler (API endpoint explorer).', 'pt_web.py', 'routes'),
  helperTool('web', 'web.middleware', 'Middleware Analyzer', 'Django MIDDLEWARE, add_middleware calls and request hooks.', 'pt_web.py', 'middleware'),
  helperTool('web', 'web.cors', 'CORS Configuration Checker', 'Finds allow-all origins and credentials combined with wildcards.', 'pt_web.py', 'cors'),
  generatorTool('web', 'web.env', 'Environment Variables Manager', 'Compare .env files with os.environ usage; offers to save a .env.example.', 'pt_web.py', 'env'),
  { id: 'web.http', section: 'web', title: 'API Request Tester', description: 'Send an HTTP request and inspect status, timing, headers and body.', run: httpTester },
  { id: 'web.jwt', section: 'web', title: 'JWT Decoder', description: 'Decode a token locally (header, claims, expiry). The signature is not verified.', run: async (c) => {
    let text = (await textSource()).trim();
    if (!text) { text = (await vscode.window.showInputBox({ title: 'JWT', password: true, ignoreFocusOut: true })) || ''; }
    if (!text) { return undefined; }
    const f = path.join(os.tmpdir(), `pt-jwt-${Date.now()}.txt`);
    await fs.promises.writeFile(f, text, { encoding: 'utf8', mode: 0o600 });
    try { return toResult(await c.svc.py.helper(c, 'pt_web.py', 'jwt', ['--text-file', f], { needsRoot: false })); } finally { await fs.promises.rm(f, { force: true }); }
  } },
  { id: 'web.headers', section: 'web', title: 'HTTP Header Analyzer', description: 'Check a URL for security headers and cookie flags, with a grade.', run: headerAnalyzer },
  { id: 'web.url', section: 'web', title: 'URL Parser', description: 'Split a URL into its parts and query parameters.', run: () => urlParser() },
  { id: 'web.openapi', section: 'web', title: 'OpenAPI Schema Viewer', description: 'Endpoints and schemas of an OpenAPI/Swagger file (JSON; YAML needs PyYAML).', run: async (c) => {
    const f = await pickFile(c, ['json', 'yaml', 'yml'], 'OpenAPI / Swagger file', false);
    return f ? toResult(await c.svc.py.helper(c, 'pt_web.py', 'openapi', ['--file', f], { needsRoot: false })) : undefined;
  } },
  { id: 'web.swagger', section: 'web', title: 'Swagger Documentation Generator', description: 'Build openapi.json from a FastAPI app (imports your app module, asks first).', run: async (c): Promise<ToolResult | undefined> => {
    const t = await c.svc.py.helper(c, 'pt_web.py', 'fastapi-targets');
    const targets = (t.targets || []) as string[];
    if (!targets.length) { return { title: 'Swagger Documentation Generator', summary: 'No FastAPI app found', blocks: [notice('info', 'No "app = FastAPI(...)" assignment was found at module level.')] }; }
    const target = targets.length === 1 ? targets[0] : await vscode.window.showQuickPick(targets, { title: 'FastAPI app' });
    if (!target) { return undefined; }
    const ok = await vscode.window.showWarningMessage(`To read the routes, Python must import ${target.split(':')[0]}. Any code that runs at import time will execute. Continue?`, { modal: true }, 'Import and generate');
    if (ok !== 'Import and generate') { return undefined; }
    const o = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Building OpenAPI document...' }, () => c.svc.py.helper(c, 'pt_web.py', 'openapi-fastapi', ['--target', target], { timeoutMs: 120000 }));
    const res = toResult(o);
    const content = String(o.content || '');
    res.after = () => offerSave(c.root, String(o.filename || 'docs/openapi.json'), content);
    return res;
  } },
];
