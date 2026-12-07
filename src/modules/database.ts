import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { offerSave } from '../core/util';
import { helperTool, toResult } from './factory';

const DB_KEY = 'pt.db.active';
const RECENT_KEY = 'pt.db.recent';

async function chooseDb(c: ToolContext): Promise<string | undefined> {
  const recent = c.svc.state.wsGet<string[]>(RECENT_KEY, []).filter((p) => fs.existsSync(p));
  const found = await vscode.workspace.findFiles('**/*.{db,sqlite,sqlite3,db3}', '**/{node_modules,.venv,venv,env,.git,.python-tools}/**', 50);
  const seen = new Set<string>();
  const items: (vscode.QuickPickItem & { p?: string })[] = [{ label: '$(folder-opened) Browse for a database file...' }];
  for (const p of [...recent, ...found.map((u) => u.fsPath)]) { if (!seen.has(p)) { seen.add(p); items.push({ label: path.basename(p), description: recent.includes(p) ? 'recent' : 'workspace', detail: p, p }); } }
  const pick = await vscode.window.showQuickPick(items, { title: 'SQLite database', matchOnDetail: true });
  if (!pick) { return undefined; }
  let p = pick.p;
  if (!p) { const r = await vscode.window.showOpenDialog({ canSelectMany: false, filters: { SQLite: ['db', 'sqlite', 'sqlite3', 'db3'], All: ['*'] }, defaultUri: c.root ? vscode.Uri.file(c.root) : undefined }); if (!r) { return undefined; } p = r[0].fsPath; }
  await c.svc.state.wsSet(DB_KEY, p);
  await c.svc.state.wsSet(RECENT_KEY, [p, ...recent.filter((x) => x !== p)].slice(0, 8));
  return p;
}

async function activeDb(c: ToolContext): Promise<string | undefined> {
  const cur = c.svc.state.wsGet<string>(DB_KEY, '');
  return cur && fs.existsSync(cur) ? cur : chooseDb(c);
}

async function dbHelper(c: ToolContext, db: string, cmd: string, extra: string[] = []) {
  return c.svc.py.helper(c, 'pt_database.py', cmd, ['--db', db, ...extra], { needsRoot: false });
}

async function tableNames(c: ToolContext, db: string): Promise<string[]> {
  const o = await dbHelper(c, db, 'tables');
  const t = o.blocks.find((b) => b.t === 'table');
  return t && t.t === 'table' ? t.rows.map((r) => String(r[0])) : [];
}

async function pickTable(c: ToolContext, db: string, title: string): Promise<string | undefined> {
  const names = await tableNames(c, db);
  if (!names.length) { throw new Error('The database has no tables.'); }
  return vscode.window.showQuickPick(names, { title });
}

async function sqlText(prompt: string): Promise<string | undefined> {
  const ed = vscode.window.activeTextEditor;
  if (ed && !ed.selection.isEmpty) { return ed.document.getText(ed.selection); }
  if (ed && ed.document.languageId === 'sql' && ed.document.getText().trim()) { return ed.document.getText(); }
  return vscode.window.showInputBox({ title: prompt, prompt: 'Tip: select SQL in the editor to run it without typing here.', ignoreFocusOut: true });
}

async function withSqlFile<T>(sql: string, fn: (file: string) => Promise<T>): Promise<T> {
  const f = path.join(os.tmpdir(), `pt-sql-${Date.now()}.sql`);
  await fs.promises.writeFile(f, sql, 'utf8');
  try { return await fn(f); } finally { await fs.promises.rm(f, { force: true }); }
}

const dbDir = (c: ToolContext) => path.join(c.root || os.tmpdir(), '.python-tools', 'db-backups');
const migDir = (c: ToolContext) => path.join(c.root as string, 'migrations');

export const databaseTools: ToolDef[] = [
  { id: 'db.select', section: 'database', title: 'Database Connection Manager', description: 'Choose the SQLite database all database tools use (recent and workspace files).', run: async (c) => {
    const p = await chooseDb(c);
    return p ? { title: 'Database Connection Manager', summary: path.basename(p), blocks: [notice('ok', `Active database: ${p}`), { t: 'text', text: 'PostgreSQL, MySQL and MongoDB connections are not supported yet.' }] } : undefined;
  } },
  { id: 'db.browse', section: 'database', title: 'SQLite Browser', description: 'Tables and views with row, column and index counts.', run: async (c) => { const db = await activeDb(c); return db ? toResult(await dbHelper(c, db, 'tables')) : undefined; } },
  { id: 'db.table', section: 'database', title: 'Table Inspector', description: 'Columns, indexes, foreign keys, CREATE statement and 50 sample rows.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const t = await pickTable(c, db, 'Table to inspect'); return t ? toResult(await dbHelper(c, db, 'table', ['--table', t])) : undefined;
  } },
  { id: 'db.query', section: 'database', title: 'SQL Query Runner', description: 'Run SQL on the active database. Read-only unless you confirm a change.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const sql = await sqlText('SQL to run'); if (!sql || !sql.trim()) { return undefined; }
    const readOnly = /^\s*(select|with|pragma\s+\w+\s*(\(.*\))?\s*;?\s*$|explain)\b/i.test(sql) && !/\b(insert|update|delete|drop|alter|create|replace)\b/i.test(sql.replace(/'[^']*'/g, ''));
    let write = false;
    if (!readOnly) {
      const ok = await vscode.window.showWarningMessage(`This SQL can change or delete data in ${path.basename(db)}. Make a backup first (Database Backup) if you need to be able to go back. Run it anyway?`, { modal: true }, 'Run and change data');
      if (ok !== 'Run and change data') { return undefined; }
      write = true;
    }
    return withSqlFile(sql, async (f) => toResult(await dbHelper(c, db, 'query', ['--sql-file', f, ...(write ? ['--write'] : [])])));
  } },
  { id: 'db.plan', section: 'database', title: 'Query Performance Analyzer', description: 'Execution plan and timing for a SELECT, with index suggestions.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const sql = await sqlText('SELECT to analyze'); if (!sql || !sql.trim()) { return undefined; }
    return withSqlFile(sql, async (f) => toResult(await dbHelper(c, db, 'plan', ['--sql-file', f])));
  } },
  { id: 'db.schema', section: 'database', title: 'Database Schema Visualizer', description: 'Mermaid ER diagram of tables, keys and relationships (offers to save).', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const o = await dbHelper(c, db, 'schema'); const res = toResult(o); const content = String(o.content || '');
    if (content.trim()) { res.after = () => offerSave(c.root, String(o.filename || 'docs/schema.md'), content); }
    return res;
  } },
  { id: 'db.compare', section: 'database', title: 'Database Comparison', description: 'Compare the schemas and row counts of two SQLite databases.', run: async (c) => {
    const a = await activeDb(c); if (!a) { return undefined; }
    const r = await vscode.window.showOpenDialog({ canSelectMany: false, openLabel: 'Compare with this database', filters: { SQLite: ['db', 'sqlite', 'sqlite3', 'db3'], All: ['*'] } });
    return r ? toResult(await dbHelper(c, a, 'compare', ['--db2', r[0].fsPath])) : undefined;
  } },
  { id: 'db.backup', section: 'database', title: 'Database Backup', description: 'Consistent copy of the active database into .python-tools/db-backups.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const out = path.join(dbDir(c), `${path.basename(db, path.extname(db))}-${new Date().toISOString().replace(/[:.]/g, '-')}.db`);
    return toResult(await dbHelper(c, db, 'backup', ['--out', out]));
  } },
  { id: 'db.restore', section: 'database', title: 'Database Restore', description: 'Restore a backup over the active database (the current state is saved first).', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    let files: string[] = [];
    try { files = (await fs.promises.readdir(dbDir(c))).filter((f) => f.endsWith('.db') && !f.startsWith('pre-restore')).sort().reverse(); } catch { /* none */ }
    if (!files.length) { return { title: 'Database Restore', summary: 'No backups', blocks: [notice('info', 'No backups found. Run "Database Backup" first.')] }; }
    const pick = await vscode.window.showQuickPick(files, { title: 'Backup to restore' }); if (!pick) { return undefined; }
    const ok = await vscode.window.showWarningMessage(`Replace the contents of ${path.basename(db)} with ${pick}? The current state is saved as pre-restore-*.db first.`, { modal: true }, 'Restore');
    if (ok !== 'Restore') { return undefined; }
    return toResult(await dbHelper(c, db, 'restore', ['--backup', path.join(dbDir(c), pick), '--out', path.join(dbDir(c), 'x')]));
  } },
  { id: 'db.exportCsv', section: 'database', title: 'Export Table to CSV', description: 'Save one table as a CSV file.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const t = await pickTable(c, db, 'Table to export'); if (!t) { return undefined; }
    const uri = await vscode.window.showSaveDialog({ defaultUri: vscode.Uri.file(path.join(c.root || os.homedir(), `${t}.csv`)), filters: { CSV: ['csv'] } }); if (!uri) { return undefined; }
    return toResult(await dbHelper(c, db, 'export-csv', ['--table', t, '--out', uri.fsPath]));
  } },
  { id: 'db.exportSql', section: 'database', title: 'Export Database to SQL', description: 'Save the whole database as a SQL dump.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const uri = await vscode.window.showSaveDialog({ defaultUri: vscode.Uri.file(path.join(c.root || os.homedir(), `${path.basename(db, path.extname(db))}.sql`)), filters: { SQL: ['sql'] } }); if (!uri) { return undefined; }
    return toResult(await dbHelper(c, db, 'export-sql', ['--out', uri.fsPath]));
  } },
  { id: 'db.importCsv', section: 'database', title: 'Import CSV into Table', description: 'Load a CSV file into a (new) table. Columns are stored as TEXT.', run: async (c) => {
    const db = await activeDb(c); if (!db) { return undefined; }
    const r = await vscode.window.showOpenDialog({ canSelectMany: false, filters: { CSV: ['csv'] }, defaultUri: c.root ? vscode.Uri.file(c.root) : undefined }); if (!r) { return undefined; }
    const t = await vscode.window.showInputBox({ title: 'Table name', value: path.basename(r[0].fsPath, '.csv').replace(/\W+/g, '_'), validateInput: (v) => (/^\w+$/.test(v) ? undefined : 'Use letters, digits and underscore') }); if (!t) { return undefined; }
    const ok = await vscode.window.showWarningMessage(`Insert the rows of ${path.basename(r[0].fsPath)} into table "${t}" of ${path.basename(db)}?`, { modal: true }, 'Import');
    return ok === 'Import' ? toResult(await dbHelper(c, db, 'import-csv', ['--table', t, '--csv', r[0].fsPath])) : undefined;
  } },
  { id: 'db.migStatus', section: 'database', title: 'Migration Status', description: 'Which migrations in ./migrations are applied, pending or edited.', run: async (c) => {
    if (!c.root) { throw new Error('Open a folder first.'); }
    const db = await activeDb(c); return db ? toResult(await dbHelper(c, db, 'migrations-status', ['--dir', migDir(c)])) : undefined;
  } },
  { id: 'db.migApply', section: 'database', title: 'Apply Migrations', description: 'Apply pending .sql migrations in order, each in its own transaction.', run: async (c) => {
    if (!c.root) { throw new Error('Open a folder first.'); }
    const db = await activeDb(c); if (!db) { return undefined; }
    const ok = await vscode.window.showWarningMessage(`Apply all pending migrations from ./migrations to ${path.basename(db)}? Each runs in a transaction and stops at the first failure.`, { modal: true }, 'Apply');
    return ok === 'Apply' ? toResult(await dbHelper(c, db, 'migrations-apply', ['--dir', migDir(c)])) : undefined;
  } },
  { id: 'db.migNew', section: 'database', title: 'New Migration', description: 'Create the next numbered .sql migration file.', run: async (c): Promise<ToolResult | undefined> => {
    if (!c.root) { throw new Error('Open a folder first.'); }
    const name = await vscode.window.showInputBox({ title: 'Migration name', prompt: 'For example: add_users_table', validateInput: (v) => (/^[a-z0-9_]+$/i.test(v) ? undefined : 'Use letters, digits and underscore') }); if (!name) { return undefined; }
    await fs.promises.mkdir(migDir(c), { recursive: true });
    const existing = (await fs.promises.readdir(migDir(c))).filter((f) => /^\d+_.*\.sql$/.test(f)).map((f) => parseInt(f, 10));
    const file = path.join(migDir(c), `${String((existing.length ? Math.max(...existing) : 0) + 1).padStart(4, '0')}_${name}.sql`);
    await fs.promises.writeFile(file, `-- ${name}\n-- Write plain SQL. It runs inside a transaction; never edit this file after it is applied.\n\n`, 'utf8');
    await vscode.window.showTextDocument(vscode.Uri.file(file));
    return { title: 'New Migration', summary: path.basename(file), blocks: [notice('ok', `Created ${path.relative(c.root, file)}`)] };
  } },
  helperTool('database', 'db.orm', 'ORM Inspector', 'SQLAlchemy, SQLModel and Django models with their fields and keys (reads your code, no database needed).', 'pt_database.py', 'orm'),
];
