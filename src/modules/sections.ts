import { SectionDef } from '../core/types';

export const SECTIONS: SectionDef[] = [
  { id: 'dashboard', title: 'Dashboard', description: 'Project health, scores, trends and quick actions.', codicon: 'dashboard', status: 'ready' },
  { id: 'intelligence', title: 'Code Intelligence', description: 'Analyze, measure and understand your Python code.', codicon: 'code', status: 'ready' },
  { id: 'debugging', title: 'Debugging', description: 'Find and fix errors faster.', codicon: 'bug', status: 'ready' },
  { id: 'environments', title: 'Environments', description: 'Create, inspect, compare and repair Python environments.', codicon: 'server-environment', status: 'ready' },
  { id: 'packages', title: 'Packages', description: 'Install, audit and understand your dependencies.', codicon: 'package', status: 'ready' },
  { id: 'quality', title: 'Code Quality', description: 'Formatting and refactoring with Ruff, Black, isort and mypy.', codicon: 'check', status: 'ready' },
  { id: 'security', title: 'Security Center', description: 'Find secrets, injection risks and vulnerable dependencies.', codicon: 'shield', status: 'ready' },
  { id: 'performance', title: 'Performance Lab', description: 'Profile and benchmark your code.', codicon: 'watch', status: 'ready' },
  { id: 'testing', title: 'Testing Center', description: 'Run tests and track coverage with pytest, unittest and Coverage.py.', codicon: 'beaker', status: 'ready' },
  { id: 'web', title: 'Web Toolkit', description: 'Django, Flask and FastAPI helpers.', codicon: 'globe', status: 'ready' },
  { id: 'data', title: 'Data Science', description: 'Inspect and clean datasets.', codicon: 'graph', status: 'ready' },
  { id: 'ai-ml', title: 'AI and ML', description: 'Model, dataset and GPU tooling.', codicon: 'hubot', status: 'ready' },
  { id: 'automation', title: 'Automation', description: 'Schedule and run repeatable tasks.', codicon: 'zap', status: 'ready' },
  { id: 'database', title: 'Database', description: 'Browse, query and migrate databases.', codicon: 'database', status: 'ready' },
  { id: 'docs', title: 'Documentation', description: 'Generate documentation from your code.', codicon: 'book', status: 'ready' },
  { id: 'generator', title: 'Project Generator', description: 'Start new projects from tested templates.', codicon: 'rocket', status: 'ready' },
  { id: 'git', title: 'Git Manager', description: 'Repository health and release helpers.', codicon: 'git-branch', status: 'ready' },
  { id: 'playground', title: 'Playground', description: 'Try code, regexes and snippets without leaving VS Code.', codicon: 'play', status: 'ready' },
  { id: 'assistant', title: 'AI Assistant', description: 'Optional assistant that understands your project. Bring your own key.', codicon: 'comment-discussion', status: 'ready' },
  { id: 'settings', title: 'Settings', description: 'Interpreter, theme and AI provider.', codicon: 'settings-gear', status: 'ready' },
];
