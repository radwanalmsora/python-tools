import * as vscode from 'vscode';
import { ToolContext } from '../core/types';

/** Lets the user pick a file: the active editor file if it matches, else workspace matches, else Browse. */
export async function pickFile(c: ToolContext, exts: string[], title: string, preferActive = true): Promise<string | undefined> {
  const ed = vscode.window.activeTextEditor;
  if (preferActive && ed && ed.document.uri.scheme === 'file' && exts.some((e) => ed.document.fileName.toLowerCase().endsWith('.' + e))) {
    if (ed.document.isDirty) { await ed.document.save(); }
    return ed.document.uri.fsPath;
  }
  const glob = `**/*.{${exts.join(',')}}`;
  const found = await vscode.workspace.findFiles(glob, '**/{node_modules,.venv,venv,env,site-packages,.git,.python-tools}/**', 150);
  const items: (vscode.QuickPickItem & { p?: string })[] = [{ label: '$(folder-opened) Browse...' }, ...found.map((u) => ({ label: vscode.workspace.asRelativePath(u), p: u.fsPath }))];
  const pick = await vscode.window.showQuickPick(items, { title });
  if (!pick) { return undefined; }
  if (pick.p) { return pick.p; }
  const r = await vscode.window.showOpenDialog({ canSelectMany: false, filters: { Files: exts }, defaultUri: c.root ? vscode.Uri.file(c.root) : undefined });
  return r ? r[0].fsPath : undefined;
}

export async function textSource(): Promise<string> {
  const ed = vscode.window.activeTextEditor;
  if (ed && !ed.selection.isEmpty) { return ed.document.getText(ed.selection); }
  return (await vscode.env.clipboard.readText()) || '';
}
