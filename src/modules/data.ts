import * as vscode from 'vscode';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { offerSave } from '../core/util';
import { toResult } from './factory';
import { pickFile } from './pickers';

const TABLE = ['csv', 'tsv', 'json', 'jsonl', 'xlsx', 'txt'];

async function run(c: ToolContext, cmd: string, file: string, extra: string[] = []) {
  return c.svc.py.helper(c, 'pt_data.py', cmd, ['--file', file, ...extra], { needsRoot: false, timeoutMs: 300000 });
}

export async function columnsOf(c: ToolContext, file: string): Promise<{ name: string; type: string }[]> {
  const o = await run(c, 'columns', file);
  return (o.columns || []) as { name: string; type: string }[];
}

function simple(id: string, title: string, description: string, cmd: string, exts: string[] = TABLE): ToolDef {
  return { id, section: 'data', title, description, run: async (c) => { const f = await pickFile(c, exts, `${title}: choose a file`); return f ? toResult(await run(c, cmd, f)) : undefined; } };
}

async function saveAs(c: ToolContext, defaultName: string, filters: Record<string, string[]>): Promise<string | undefined> {
  const uri = await vscode.window.showSaveDialog({ defaultUri: vscode.Uri.file(path.join(c.root || os.homedir(), defaultName)), filters });
  return uri?.fsPath;
}

export const dataTools: ToolDef[] = [
  simple('data.csv', 'CSV Viewer', 'Rows, column types and a preview of a CSV/TSV file.', 'view', ['csv', 'tsv', 'txt']),
  simple('data.json', 'JSON Data Viewer', 'View a JSON/JSONL list of records as a table.', 'view', ['json', 'jsonl']),
  simple('data.excel', 'Excel Data Inspector', 'Preview the first sheet of an .xlsx file (no Excel or extra packages needed).', 'view', ['xlsx']),
  simple('data.stats', 'Data Statistics Generator', 'Per column: type, missing, unique, min, max, mean, median, std dev.', 'stats'),
  simple('data.missing', 'Missing Values Detector', 'Which columns have gaps, how many, and a bar chart.', 'missing'),
  { id: 'data.dups', section: 'data', title: 'Duplicate Rows Detector', description: 'Find repeated rows, optionally by key columns.', run: async (c) => {
    const f = await pickFile(c, TABLE, 'Duplicate Rows Detector: choose a file'); if (!f) { return undefined; }
    const keys = await vscode.window.showInputBox({ title: 'Key columns (optional)', prompt: 'Comma-separated column names. Leave empty to compare whole rows.', ignoreFocusOut: true });
    if (keys === undefined) { return undefined; }
    return toResult(await run(c, 'dups', f, keys ? ['--keys', keys] : []));
  } },
  simple('data.types', 'Data Type Analyzer', 'Detected types with cleaning suggestions (numbers stored as text, odd dates, IDs).', 'types'),
  { id: 'data.clean', section: 'data', title: 'Data Cleaner', description: 'Trim cells, drop empty and duplicate rows into a new CSV (original untouched).', run: async (c) => {
    const f = await pickFile(c, TABLE, 'Data Cleaner: choose a file'); if (!f) { return undefined; }
    const out = await saveAs(c, path.basename(f, path.extname(f)) + '.cleaned.csv', { CSV: ['csv'] }); if (!out) { return undefined; }
    return toResult(await run(c, 'clean', f, ['--out', out]));
  } },
  { id: 'data.compare', section: 'data', title: 'Dataset Comparison', description: 'Compare two datasets: columns, types and rows (by key columns if given).', run: async (c) => {
    const a = await pickFile(c, TABLE, 'First dataset', false); if (!a) { return undefined; }
    const b = await pickFile(c, TABLE, 'Second dataset', false); if (!b) { return undefined; }
    const keys = await vscode.window.showInputBox({ title: 'Key columns (optional)', prompt: 'Comma-separated, to see changed cells row by row.', ignoreFocusOut: true });
    if (keys === undefined) { return undefined; }
    return toResult(await run(c, 'compare', a, ['--file2', b, ...(keys ? ['--keys', keys] : [])]));
  } },
  { id: 'data.chart', section: 'data', title: 'Data Visualization', description: 'Histogram of a numeric column or top values of a text column.', run: async (c) => {
    const f = await pickFile(c, TABLE, 'Data Visualization: choose a file'); if (!f) { return undefined; }
    const cols = await columnsOf(c, f);
    const col = await vscode.window.showQuickPick(cols.map((x) => ({ label: x.name, description: x.type })), { title: 'Column to chart' }); if (!col) { return undefined; }
    return toResult(await run(c, 'chart', f, ['--column', col.label]));
  } },
  { id: 'data.convert', section: 'data', title: 'Data Converter', description: 'Convert between CSV, JSON, JSONL (numbers and booleans are typed).', run: async (c) => {
    const f = await pickFile(c, TABLE, 'Data Converter: choose a file'); if (!f) { return undefined; }
    const out = await saveAs(c, path.basename(f, path.extname(f)) + (f.toLowerCase().endsWith('.csv') ? '.json' : '.csv'), { 'CSV, JSON, JSONL': ['csv', 'json', 'jsonl'] }); if (!out) { return undefined; }
    return toResult(await run(c, 'convert', f, ['--out', out]));
  } },
  { id: 'data.notebook', section: 'data', title: 'Notebook Utilities', description: 'Summarize a .ipynb, export it to a .py script, or save a copy without outputs.', run: async (c): Promise<ToolResult | undefined> => {
    const f = await pickFile(c, ['ipynb'], 'Notebook'); if (!f) { return undefined; }
    const act = await vscode.window.showQuickPick([{ label: 'Summary and problems', id: 'summary' }, { label: 'Export to Python script', id: 'script' }, { label: 'Save a copy without outputs', id: 'strip' }], { title: 'Notebook action' }); if (!act) { return undefined; }
    const id = (act as any).id as string;
    if (id === 'strip') {
      const out = await saveAs(c, path.basename(f, '.ipynb') + '.clean.ipynb', { Notebook: ['ipynb'] }); if (!out) { return undefined; }
      return toResult(await run(c, 'notebook', f, ['--action', 'strip', '--out', out]));
    }
    const o = await run(c, 'notebook', f, ['--action', id]);
    const res = toResult(o);
    if (id === 'script' && o.content) { res.after = () => offerSave(c.root, String(o.filename), String(o.content)); }
    return res;
  } },
];
