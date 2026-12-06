import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { activePythonDoc, ensureModule, offerSave, resultToMarkdown } from '../core/util';
import { helperTool, toResult } from './factory';

const LONG = { timeoutMs: 900000 };

function runTool(id: string, title: string, description: string, extra: string[]): ToolDef {
  return {
    id, section: 'testing', title, description,
    run: async (c) => {
      const o = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `${title}: running tests...` }, () => c.svc.py.helper(c, 'pt_testing.py', 'run', extra, LONG));
      return toResult(o);
    },
  };
}

function fileTool(id: string, title: string, description: string, command: string, defaultName: string): ToolDef {
  return {
    id, section: 'testing', title, description,
    run: async (c) => {
      const doc = await activePythonDoc();
      const o = await c.svc.py.helper(c, 'pt_testing.py', command, ['--file', doc.uri.fsPath]);
      const res = toResult(o);
      const content = String(o.content || '');
      if (content.trim()) {
        const rel = command === 'gen-tests' ? path.join('tests', String(o.filename || defaultName)) : String(o.filename || defaultName);
        res.after = () => offerSave(c.root, rel, content);
      }
      return res;
    },
  };
}

export const testingTools: ToolDef[] = [
  runTool('test.run', 'Test Runner', 'Run all tests (pytest if installed, otherwise unittest).', []),
  runTool('test.failed', 'Failed Test Analyzer', 'Run the tests and show only failures with messages and tracebacks.', ['--failed-only']),
  helperTool('testing', 'test.explorer', 'Test Explorer', 'Every test class and function, with markers and locations.', 'pt_testing.py', 'explorer'),
  {
    id: 'test.coverage', section: 'testing', title: 'Coverage Analyzer', description: 'Line and branch coverage per file with Coverage.py.',
    run: async (c) => {
      if (!(await ensureModule(c, 'coverage', 'coverage'))) { return undefined; }
      const o = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Measuring coverage...' }, () => c.svc.py.helper(c, 'pt_testing.py', 'coverage', [], LONG));
      return toResult(o);
    },
  },
  helperTool('testing', 'test.missing', 'Missing Test Detector', 'Public functions and classes that no test mentions.', 'pt_testing.py', 'missing'),
  fileTool('test.generate', 'Unit Test Generator', 'Create pytest stubs for the active file (stubs skip until you fill them in).', 'gen-tests', 'test_module.py'),
  fileTool('test.mock', 'Mock Generator', 'Find file, network, clock and process calls in the active file and generate patch() snippets.', 'mocks', 'mocks_snippet.py'),
  fileTool('test.fixture', 'Fixture Generator', 'Generate pytest fixtures for the classes in the active file.', 'fixtures', 'conftest.py'),
  {
    id: 'test.report', section: 'testing', title: 'Test Report Generator', description: 'Run the tests and save a Markdown report in .python-tools.',
    run: async (c): Promise<ToolResult | undefined> => {
      if (!c.root) { throw new Error('Open a folder first.'); }
      const o = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Running tests for the report...' }, () => c.svc.py.helper(c, 'pt_testing.py', 'run', [], LONG));
      const res = toResult(o);
      const file = path.join(c.root, '.python-tools', 'test-report.md');
      await fs.promises.mkdir(path.dirname(file), { recursive: true });
      await fs.promises.writeFile(file, resultToMarkdown(res), 'utf8');
      res.blocks.unshift(notice('ok', 'Report saved to .python-tools/test-report.md'));
      return res;
    },
  },
];
