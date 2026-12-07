import * as vscode from 'vscode';
import type { PythonService } from './python';
import type { StateService } from './state';
import type { Logger } from './logger';
import type { AiService } from '../modules/ai';

export type Tone = 'ok' | 'warn' | 'bad' | 'info';
export type Cell = string | number | null;
export interface FileLink { file: string; line?: number | null }

export type Block =
  | { t: 'stats'; items: { label: string; value: string | number; tone?: Tone }[] }
  | { t: 'table'; columns: string[]; rows: Cell[][]; links?: (FileLink | null)[] }
  | { t: 'bars'; title?: string; unit?: string; items: { label: string; value: number }[] }
  | { t: 'text'; text: string }
  | { t: 'kv'; items: [string, string][] }
  | { t: 'notice'; tone: Tone; text: string };

export interface ToolResult {
  title: string;
  summary?: string;
  blocks: Block[];
  metrics?: unknown;
  /** Optional follow-up (for example a save prompt) run after the result is shown. */
  after?: () => Promise<void>;
}

export type SectionStatus = 'ready' | 'planned';
export interface SectionDef {
  id: string;
  title: string;
  description: string;
  codicon: string;
  status: SectionStatus;
  planned?: string[];
}

export interface Services {
  ext: vscode.ExtensionContext;
  log: Logger;
  py: PythonService;
  state: StateService;
  ai: AiService;
}

export interface ToolContext {
  svc: Services;
  root: string | undefined;
  token: vscode.CancellationToken;
}

export interface ToolDef {
  id: string;
  section: string;
  title: string;
  description: string;
  ai?: boolean;
  run: (c: ToolContext) => Promise<ToolResult | undefined>;
}

export interface Overview {
  ts: number;
  workspace: string;
  pythonVersion: string;
  interpreter: string;
  envLabel: string;
  packages: number | null;
  metrics: any | null;
  error?: string;
}

export function notice(tone: Tone, text: string): Block {
  return { t: 'notice', tone, text };
}
