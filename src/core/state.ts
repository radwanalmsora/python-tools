import * as vscode from 'vscode';
import { Overview } from './types';

export interface HistoryEntry { ts: number; tool: string; title: string; ok: boolean; ms: number; summary?: string }
export interface ErrorEntry { ts: number; type: string; message: string; file?: string | null; line?: number | null; source: string }
export interface ScorePoint { ts: number; health: number; quality: number; security: number; performance: number }

export interface ErrorEntry { ts: number; type: string; message: string; file?: string; line?: number; source: string }
const MAX_HISTORY = 100;
const MAX_SCORES = 40;

export class StateService {
  private overview: Overview | undefined;
  constructor(private ctx: vscode.ExtensionContext) {}

  favorites(): string[] { return this.ctx.globalState.get<string[]>('pt.favorites', []); }
  async toggleFavorite(id: string): Promise<string[]> {
    const set = new Set(this.favorites());
    if (set.has(id)) { set.delete(id); } else { set.add(id); }
    const list = Array.from(set);
    await this.ctx.globalState.update('pt.favorites', list);
    return list;
  }

  history(): HistoryEntry[] { return this.ctx.globalState.get<HistoryEntry[]>('pt.history', []); }
  async addHistory(e: HistoryEntry): Promise<HistoryEntry[]> {
    const list = [e, ...this.history()].slice(0, MAX_HISTORY);
    await this.ctx.globalState.update('pt.history', list);
    return list;
  }
  async clearHistory(): Promise<void> { await this.ctx.globalState.update('pt.history', []); }

  errors(): ErrorEntry[] { return this.ctx.workspaceState.get<ErrorEntry[]>('pt.errors', []); }
  async addError(e: ErrorEntry): Promise<void> { await this.ctx.workspaceState.update('pt.errors', [e, ...this.errors()].slice(0, 200)); }
  async clearErrors(): Promise<void> { await this.ctx.workspaceState.update('pt.errors', []); }

  errors(): ErrorEntry[] { return this.ctx.workspaceState.get<ErrorEntry[]>('pt.errors', []); }
  async addError(e: ErrorEntry): Promise<void> { await this.ctx.workspaceState.update('pt.errors', [e, ...this.errors()].slice(0, 200)); }
  async clearErrors(): Promise<void> { await this.ctx.workspaceState.update('pt.errors', []); }

  scores(): ScorePoint[] { return this.ctx.workspaceState.get<ScorePoint[]>('pt.scores', []); }
  async addScore(p: ScorePoint): Promise<ScorePoint[]> {
    const list = this.scores();
    const last = list[list.length - 1];
    if (last && p.ts - last.ts < 5 * 60 * 1000 && last.health === p.health && last.quality === p.quality && last.security === p.security) { return list; }
    const next = [...list, p].slice(-MAX_SCORES);
    await this.ctx.workspaceState.update('pt.scores', next);
    return next;
  }

  getOverview(): Overview | undefined { return this.overview; }
  setOverview(o: Overview): void { this.overview = o; }
}
