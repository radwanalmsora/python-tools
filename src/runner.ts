import * as vscode from 'vscode';
import { Services, ToolDef, ToolResult, Block } from './core/types';
import { HistoryEntry } from './core/state';

export interface ResultPayload {
  id: string; ts: number; ms: number; title: string; summary?: string; blocks: Block[]; error?: string;
}
export type RunEvent =
  | { type: 'start'; id: string }
  | { type: 'result'; payload: ResultPayload }
  | { type: 'done'; id: string }
  | { type: 'history'; history: HistoryEntry[] };

export class ToolRunner {
  private emitter = new vscode.EventEmitter<RunEvent>();
  readonly onEvent = this.emitter.event;
  readonly lastResults = new Map<string, ResultPayload>();
  private running = new Set<string>();

  constructor(private svc: Services, readonly tools: ToolDef[]) {}

  find(id: string): ToolDef | undefined { return this.tools.find((t) => t.id === id); }
  isRunning(id: string): boolean { return this.running.has(id); }

  async run(id: string): Promise<void> {
    const tool = this.find(id);
    if (!tool || this.running.has(id)) { return; }
    this.running.add(id);
    this.emitter.fire({ type: 'start', id });
    const started = Date.now();
    let result: ToolResult | undefined;
    let error: string | undefined;
    try {
      if (!vscode.workspace.isTrusted) {
        throw new Error('This workspace is not trusted. Trust the workspace to let Python Tools run Python and pip.');
      }
      const src = new vscode.CancellationTokenSource();
      result = await tool.run({ svc: this.svc, root: this.svc.py.workspaceRoot(), token: src.token });
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
      this.svc.log.error(`Tool ${id} failed`, e);
    }
    this.running.delete(id);
    const ms = Date.now() - started;
    if (result || error) {
      const payload: ResultPayload = { id, ts: Date.now(), ms, title: result?.title || tool.title, summary: result?.summary, blocks: result?.blocks || [], error };
      this.lastResults.set(id, payload);
      this.emitter.fire({ type: 'result', payload });
      const history = await this.svc.state.addHistory({ ts: payload.ts, tool: id, title: tool.title, ok: !error, ms, summary: error || result?.summary });
      this.emitter.fire({ type: 'history', history });
    } else {
      this.emitter.fire({ type: 'done', id });
    }
    if (result?.after) {
      try { await result.after(); } catch (e) { this.svc.log.error(`Follow-up of ${id} failed`, e); }
    }
  }
}
