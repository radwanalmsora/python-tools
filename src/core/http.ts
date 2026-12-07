import * as https from 'https';
import * as http from 'http';
import { URL } from 'url';

export interface HttpResponse { status: number; text: string; json: any; headers: Record<string, string | string[] | undefined>; ms: number; truncated: boolean }

export function request(
  url: string,
  opts: { method?: string; headers?: Record<string, string>; body?: unknown; rawBody?: string; timeoutMs?: number } = {}
): Promise<HttpResponse> {
  return new Promise((resolve, reject) => {
    const started = Date.now();
    let u: URL;
    try { u = new URL(url); } catch { reject(new Error('Invalid URL: ' + url)); return; }
    const lib = u.protocol === 'http:' ? http : https;
    const payload = opts.rawBody !== undefined ? opts.rawBody : opts.body === undefined ? undefined : JSON.stringify(opts.body);
    const headers: Record<string, string> = { 'User-Agent': 'python-tools-vscode', Accept: 'application/json', ...(opts.headers || {}) };
    if (payload !== undefined) {
      if (!Object.keys(headers).some((k) => k.toLowerCase() === 'content-type')) { headers['Content-Type'] = 'application/json'; }
      headers['Content-Length'] = String(Buffer.byteLength(payload));
    }
    const req = lib.request(u, { method: opts.method || (payload ? 'POST' : 'GET'), headers }, (res) => {
      const chunks: Buffer[] = [];
      let size = 0;
      let truncated = false;
      res.on('data', (c: Buffer) => { size += c.length; if (size <= 5 * 1024 * 1024) { chunks.push(c); } else { truncated = true; } });
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let json: any = undefined;
        try { json = JSON.parse(text); } catch { /* not JSON */ }
        resolve({ status: res.statusCode || 0, text, json, headers: res.headers, ms: Date.now() - started, truncated });
      });
    });
    req.setTimeout(opts.timeoutMs || 60000, () => req.destroy(new Error('Request timed out')));
    req.on('error', reject);
    if (payload !== undefined) { req.write(payload); }
    req.end();
  });
}
