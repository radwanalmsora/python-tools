import * as vscode from 'vscode';
import { SECTIONS } from '../modules/sections';
import { ToolDef } from '../core/types';

type Node = { kind: 'section'; id: string } | { kind: 'tool'; tool: ToolDef };

export class ToolsTree implements vscode.TreeDataProvider<Node> {
  private emitter = new vscode.EventEmitter<void>();
  readonly onDidChangeTreeData = this.emitter.event;
  constructor(private tools: ToolDef[]) {}
  refresh(): void { this.emitter.fire(); }

  getTreeItem(n: Node): vscode.TreeItem {
    if (n.kind === 'section') {
      const s = SECTIONS.find((x) => x.id === n.id)!;
      const kids = this.tools.filter((t) => t.section === s.id);
      const item = new vscode.TreeItem(s.title, kids.length ? vscode.TreeItemCollapsibleState.Collapsed : vscode.TreeItemCollapsibleState.None);
      item.iconPath = new vscode.ThemeIcon(s.codicon);
      item.description = s.status === 'planned' ? 'planned' : '';
      item.tooltip = s.description;
      item.command = { command: 'pythonTools.openSection', title: 'Open', arguments: [s.id] };
      item.contextValue = 'section';
      return item;
    }
    const item = new vscode.TreeItem(n.tool.title, vscode.TreeItemCollapsibleState.None);
    item.tooltip = n.tool.description + (n.tool.ai ? '\n(Optional AI feature: needs your API key or a local model)' : '');
    item.iconPath = new vscode.ThemeIcon(n.tool.ai ? 'sparkle' : 'play');
    item.command = { command: 'pythonTools.runTool', title: 'Run', arguments: [n.tool.id] };
    return item;
  }

  getChildren(n?: Node): Node[] {
    if (!n) { return SECTIONS.filter((s) => s.id !== 'dashboard').map((s) => ({ kind: 'section', id: s.id })); }
    if (n.kind === 'section') { return this.tools.filter((t) => t.section === n.id).map((tool) => ({ kind: 'tool', tool })); }
    return [];
  }
}
