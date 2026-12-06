import * as vscode from 'vscode';
import { request } from '../core/http';
import { Logger } from '../core/logger';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';

export type Provider = 'none' | 'openai' | 'anthropic' | 'gemini' | 'ollama';
const PROVIDERS: { id: Exclude<Provider, 'none'>; label: string; needsKey: boolean }[] = [
  { id: 'openai', label: 'OpenAI', needsKey: true },
  { id: 'anthropic', label: 'Claude (Anthropic)', needsKey: true },
  { id: 'gemini', label: 'Google Gemini', needsKey: true },
  { id: 'ollama', label: 'Ollama (local models)', needsKey: false },
];
const MAX_CHARS = 60000;

export class AiService {
  constructor(private ctx: vscode.ExtensionContext, private log: Logger) {}

  private cfg() { return vscode.workspace.getConfiguration('pythonTools'); }
  provider(): Provider { return (this.cfg().get<string>('ai.provider') || 'none') as Provider; }
  private keyName(p: string): string { return `pythonTools.ai.key.${p}`; }
  async hasKey(p: string): Promise<boolean> { return !!(await this.ctx.secrets.get(this.keyName(p))); }
  private model(p: Provider): string {
    const m = this.cfg().get<Record<string, string>>('ai.models') || {};
    return m[p] || ({ openai: 'gpt-4o-mini', anthropic: 'claude-sonnet-5-5', gemini: 'gemini-2.0-flash', ollama: 'llama3.1' } as Record<string, string>)[p];
  }

  async status(): Promise<{ provider: Provider; label: string; needsKey: boolean; hasKey: boolean; keys: Record<string, boolean> }> {
    const p = this.provider();
    const info = PROVIDERS.find((x) => x.id === p);
    const keys: Record<string, boolean> = {};
    for (const x of PROVIDERS) { keys[x.id] = x.needsKey ? await this.hasKey(x.id) : true; }
    return { provider: p, label: info ? info.label : 'Off', needsKey: info ? info.needsKey : false, hasKey: p === 'none' ? false : keys[p], keys };
  }

  async selectProvider(): Promise<boolean> {
    const cur = this.provider();
    const pick = await vscode.window.showQuickPick([
      { label: 'Off', description: 'Disable all AI features', id: 'none' },
      ...PROVIDERS.map((p) => ({ label: p.label, description: p.id === cur ? 'current' : p.needsKey ? 'requires your API key' : 'runs on your machine, no key', id: p.id })),
    ], { title: 'AI provider (optional)' });
    if (!pick) { return false; }
    await this.cfg().update('ai.provider', (pick as any).id, vscode.ConfigurationTarget.Global);
    return true;
  }

  async manageKeys(): Promise<void> {
    const pick = await vscode.window.showQuickPick(PROVIDERS.filter((p) => p.needsKey).map((p) => ({ label: p.label, id: p.id })), { title: 'Manage API keys (stored in VS Code SecretStorage)' });
    if (!pick) { return; }
    const has = await this.hasKey(pick.id);
    const actions = [{ label: has ? 'Update key' : 'Add key', id: 'set' }, ...(has ? [{ label: 'Remove key', id: 'remove' }, { label: 'Test key', id: 'test' }] : [])];
    const act = await vscode.window.showQuickPick(actions, { title: pick.label });
    if (!act) { return; }
    if (act.id === 'set') {
      const key = await vscode.window.showInputBox({ title: `${pick.label} API key`, prompt: 'The key is stored encrypted by VS Code and never written to settings or logs.', password: true, ignoreFocusOut: true, validateInput: (v) => (v.trim().length < 8 ? 'That looks too short for an API key' : undefined) });
      if (!key) { return; }
      await this.ctx.secrets.store(this.keyName(pick.id), key.trim());
      vscode.window.showInformationMessage(`${pick.label} key saved.`);
    } else if (act.id === 'remove') {
      await this.ctx.secrets.delete(this.keyName(pick.id));
      vscode.window.showInformationMessage(`${pick.label} key removed.`);
    } else {
      try {
        await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Testing key...' }, () => this.call(pick.id as Provider, 'You are a connectivity test.', 'Reply with the single word: ok'));
        vscode.window.showInformationMessage(`${pick.label} key works.`);
      } catch (e) { vscode.window.showErrorMessage(`${pick.label}: ${(e as Error).message}`); }
    }
  }

  /** Sends a prompt to the selected provider after making sure the user approved. */
  async ask(system: string, user: string, what: string): Promise<string> {
    let p = this.provider();
    if (p === 'none') {
      const go = await vscode.window.showInformationMessage('AI features are optional and currently off. Choose a provider to continue?', 'Choose provider', 'Cancel');
      if (go !== 'Choose provider' || !(await this.selectProvider())) { throw new Error('AI is turned off. Pick a provider in Settings to use this feature.'); }
      p = this.provider();
      if (p === 'none') { throw new Error('AI is turned off.'); }
    }
    const info = PROVIDERS.find((x) => x.id === p)!;
    if (info.needsKey && !(await this.hasKey(p))) {
      const go = await vscode.window.showInformationMessage(`${info.label} needs your API key. Add it now?`, 'Add key', 'Cancel');
      if (go === 'Add key') { await this.manageKeys(); }
      if (!(await this.hasKey(p))) { throw new Error(`No API key for ${info.label}. Add one in Settings > AI keys.`); }
    }
    const local = p === 'ollama' && /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])/i.test(this.cfg().get<string>('ai.ollamaUrl') || '');
    if (!local && this.cfg().get<boolean>('ai.confirmBeforeSending', true)) {
      const ok = await vscode.window.showWarningMessage(`Send ${what} (${user.length.toLocaleString()} characters) to ${info.label}? Nothing is sent without your approval.`, { modal: true, detail: 'You can turn this prompt off with the setting "pythonTools.ai.confirmBeforeSending".' }, 'Send');
      if (ok !== 'Send') { throw new Error('Cancelled. Nothing was sent.'); }
    }
    return this.call(p, system, user);
  }

  private async call(p: Provider, system: string, user: string): Promise<string> {
    const model = this.model(p);
    const key = p !== 'ollama' && p !== 'none' ? (await this.ctx.secrets.get(this.keyName(p))) || '' : '';
    this.log.info(`AI request: provider=${p} model=${model} chars=${user.length}`);
    let r;
    if (p === 'openai') {
      r = await request('https://api.openai.com/v1/chat/completions', { headers: { Authorization: `Bearer ${key}` }, body: { model, messages: [{ role: 'system', content: system }, { role: 'user', content: user }] }, timeoutMs: 120000 });
      this.check(r, p);
      return r.json?.choices?.[0]?.message?.content || '';
    }
    if (p === 'anthropic') {
      r = await request('https://api.anthropic.com/v1/messages', { headers: { 'x-api-key': key, 'anthropic-version': '2023-06-01' }, body: { model, max_tokens: 4096, system, messages: [{ role: 'user', content: user }] }, timeoutMs: 120000 });
      this.check(r, p);
      return (r.json?.content || []).map((b: any) => b.text || '').join('');
    }
    if (p === 'gemini') {
      r = await request(`https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`, { headers: { 'x-goog-api-key': key }, body: { systemInstruction: { parts: [{ text: system }] }, contents: [{ role: 'user', parts: [{ text: user }] }] }, timeoutMs: 120000 });
      this.check(r, p);
      return (r.json?.candidates?.[0]?.content?.parts || []).map((x: any) => x.text || '').join('');
    }
    if (p === 'ollama') {
      const base = (this.cfg().get<string>('ai.ollamaUrl') || 'http://localhost:11434').replace(/\/$/, '');
      try { r = await request(`${base}/api/chat`, { body: { model, stream: false, messages: [{ role: 'system', content: system }, { role: 'user', content: user }] }, timeoutMs: 300000 }); }
      catch { throw new Error(`Could not reach Ollama at ${base}. Is it running (ollama serve)?`); }
      this.check(r, p);
      return r.json?.message?.content || '';
    }
    throw new Error('No AI provider selected.');
  }

  private check(r: { status: number; json: any; text: string }, p: string): void {
    if (r.status >= 200 && r.status < 300) { return; }
    const msg = r.json?.error?.message || r.json?.error || r.text.slice(0, 200);
    const hint = r.status === 401 || r.status === 403 ? ' Check your API key.' : r.status === 404 && p === 'ollama' ? ' Pull the model first (ollama pull <model>) or change pythonTools.ai.models.' : r.status === 404 ? ' Check the model name in pythonTools.ai.models.' : r.status === 429 ? ' Rate limit or quota reached.' : '';
    throw new Error(`${p} returned HTTP ${r.status}: ${typeof msg === 'string' ? msg : JSON.stringify(msg)}.${hint}`);
  }
}

// ---------------------------------------------------------------- tools
interface EditorCtx { file: string; code: string; selection: boolean; language: string; truncated: boolean }

function editorContext(): EditorCtx {
  const ed = vscode.window.activeTextEditor;
  if (!ed) { throw new Error('Open a Python file in the editor first.'); }
  const sel = ed.selection;
  const selection = !sel.isEmpty;
  let code = selection ? ed.document.getText(sel) : ed.document.getText();
  const truncated = code.length > MAX_CHARS;
  if (truncated) { code = code.slice(0, MAX_CHARS); }
  return { file: vscode.workspace.asRelativePath(ed.document.uri), code, selection, language: ed.document.languageId, truncated };
}

const SYS = 'You are a senior Python engineer helping inside VS Code. Be accurate and concise. Use Markdown with fenced code blocks. If you are unsure, say so instead of guessing.';

function codeTool(id: string, title: string, description: string, instruction: string): ToolDef {
  return {
    id, section: 'assistant', title, description, ai: true,
    run: async (c) => {
      const e = editorContext();
      const prompt = `${instruction}\n\nFile: ${e.file}${e.selection ? ' (selected code)' : ''}\n\n\`\`\`python\n${e.code}\n\`\`\`${e.truncated ? '\n\n(The file was truncated to fit.)' : ''}`;
      const text = await c.svc.ai.ask(SYS, prompt, `${e.selection ? 'the selected code' : 'the contents of ' + e.file}`);
      return aiResult(title, e.file, text);
    },
  };
}

function aiResult(title: string, subject: string, text: string): ToolResult {
  return { title, summary: subject, blocks: [{ t: 'text', text: text || '(empty response)' }, notice('info', 'AI output can contain mistakes. Review it before using it.')] };
}

async function structure(c: ToolContext): Promise<string> {
  const o = await c.svc.py.helper(c, 'pt_analyzer.py', 'summary');
  const t = o.blocks.find((b) => b.t === 'text');
  return t && t.t === 'text' ? t.text : '';
}

export const aiTools: ToolDef[] = [
  {
    id: 'ai.project', section: 'assistant', title: 'Explain Project', description: 'Explain the whole project from its structure (file, class and function names only).', ai: true,
    run: async (c) => aiResult('Explain Project', 'Project structure', await c.svc.ai.ask(SYS, `Explain what this Python project probably does, how it is organised, and where to start reading. Only names are provided, not code.\n\n${await structure(c)}`, 'the project structure (names only, no source code)')),
  },
  codeTool('ai.file', 'Explain File', 'Explain the active file (or the selected code).', 'Explain what this code does, step by step, in plain language. Mention anything surprising.'),
  codeTool('ai.function', 'Explain Function', 'Explain the selected function.', 'Explain this function: purpose, parameters, return value, edge cases and complexity.'),
  {
    id: 'ai.fix', section: 'assistant', title: 'Fix Error', description: 'Analyze the errors VS Code reports in the active file and propose a fix.', ai: true,
    run: async (c) => {
      const e = editorContext();
      const ed = vscode.window.activeTextEditor as vscode.TextEditor;
      const diags = vscode.languages.getDiagnostics(ed.document.uri).filter((d) => d.severity <= vscode.DiagnosticSeverity.Warning).slice(0, 20);
      if (!diags.length) { return { title: 'Fix Error', summary: 'No problems reported', blocks: [notice('info', 'VS Code reports no errors or warnings for the active file. Install a Python language server (Pylance) or paste the error into "Project Q&A".')] }; }
      const list = diags.map((d) => `Line ${d.range.start.line + 1}: ${d.message}`).join('\n');
      const text = await c.svc.ai.ask(SYS, `Diagnose these problems and give the corrected code. State the cause, the file and line, and the fix.\n\nProblems:\n${list}\n\n\`\`\`python\n${e.code}\n\`\`\``, `the problems and contents of ${e.file}`);
      return aiResult('Fix Error', e.file, text);
    },
  },
  codeTool('ai.refactor', 'Refactor Code', 'Suggest a cleaner structure with the refactored code.', 'Suggest concrete refactorings (naming, structure, duplication, readability). Show the refactored code and explain each change. Keep behavior identical.'),
  codeTool('ai.tests', 'Generate Tests', 'Write pytest tests for the active code.', 'Write pytest unit tests for this code: normal cases, edge cases and error cases. Use fixtures and parametrization where helpful. Return one complete test file.'),
  codeTool('ai.docs', 'Generate Documentation', 'Write docstrings and a short usage guide.', 'Add Google-style docstrings to every public function and class and return the complete updated code, followed by a short usage example.'),
  codeTool('ai.bugs', 'Detect Bugs', 'Look for likely bugs and logic errors.', 'Review this code for bugs, logic errors, unhandled edge cases and race conditions. For each issue give the line, why it is a problem and a fix. If you find none, say so.'),
  codeTool('ai.optimize', 'Optimize Code', 'Suggest performance improvements.', 'Find performance problems (algorithmic complexity, repeated work, I/O, memory) and show optimized code. Explain the expected gain and any trade-offs.'),
  codeTool('ai.security', 'Security Review', 'Review the code for security problems.', 'Perform a security review: injection, unsafe deserialization, secrets, path traversal, weak crypto, unsafe subprocess use. For each issue give the line, severity and a fix.'),
  {
    id: 'ai.generate', section: 'assistant', title: 'Generate Code', description: 'Describe what you want and get Python code.', ai: true,
    run: async (c) => {
      const req = await vscode.window.showInputBox({ title: 'What should the code do?', prompt: 'Describe the function, script or class you need', ignoreFocusOut: true });
      if (!req) { return undefined; }
      return aiResult('Generate Code', req, await c.svc.ai.ask(SYS, `Write Python code for the following request. Include type hints and brief docstrings. Return runnable code and a short explanation.\n\nRequest: ${req}`, 'your request'));
    },
  },
  {
    id: 'ai.qa', section: 'assistant', title: 'Project Q&A', description: 'Ask a question about your project (sends structure only).', ai: true,
    run: async (c) => {
      const q = await vscode.window.showInputBox({ title: 'Ask about your project', prompt: 'For example: where is configuration loaded?', ignoreFocusOut: true });
      if (!q) { return undefined; }
      return aiResult('Project Q&A', q, await c.svc.ai.ask(SYS, `Answer the question using only this project structure (file, class and function names, no code). Say what you would need to see to be sure.\n\nQuestion: ${q}\n\n${await structure(c)}`, 'your question and the project structure (names only)'));
    },
  },
];

export const settingsTools: ToolDef[] = [
  { id: 'settings.interpreter', section: 'settings', title: 'Select Interpreter', description: 'Choose the Python interpreter used by all tools.', run: async () => { await vscode.commands.executeCommand('pythonTools.selectInterpreter'); return undefined; } },
  { id: 'settings.aiProvider', section: 'settings', title: 'AI Provider', description: 'Choose OpenAI, Claude, Gemini, Ollama or turn AI off.', run: async (c) => { if (await c.svc.ai.selectProvider()) { await vscode.commands.executeCommand('pythonTools.refresh', 'ai'); } return undefined; } },
  { id: 'settings.aiKeys', section: 'settings', title: 'AI API Keys', description: 'Add, update, test or remove keys. Stored in VS Code SecretStorage.', run: async (c) => { await c.svc.ai.manageKeys(); await vscode.commands.executeCommand('pythonTools.refresh', 'ai'); return undefined; } },
  { id: 'settings.openSettings', section: 'settings', title: 'Open Extension Settings', description: 'Open all Python Tools settings.', run: async () => { await vscode.commands.executeCommand('workbench.action.openSettings', '@ext:radwanalmsora.python-tools'); return undefined; } },
  { id: 'settings.clearHistory', section: 'settings', title: 'Clear Activity History', description: 'Remove the list of recent operations.', run: async (c) => { await c.svc.state.clearHistory(); await vscode.commands.executeCommand('pythonTools.refresh', 'history'); return undefined; } },
];
