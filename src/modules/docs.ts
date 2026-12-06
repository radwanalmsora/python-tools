import { ToolDef } from '../core/types';
import { helperTool, generatorTool } from './factory';

export const docsTools: ToolDef[] = [
  generatorTool('docs', 'docs.readme', 'README Generator', 'Build a README from facts found in your project (offers to save).', 'pt_docs.py', 'readme'),
  generatorTool('docs', 'docs.api', 'API Documentation Generator', 'Markdown reference of public modules, classes and functions with signatures and docstrings.', 'pt_docs.py', 'api'),
  generatorTool('docs', 'docs.architecture', 'Project Documentation Generator', 'Module overview, entry points, dependencies and import graph.', 'pt_docs.py', 'architecture'),
  generatorTool('docs', 'docs.classes', 'Mermaid Class Diagram', 'Classes, methods and inheritance as a Mermaid diagram.', 'pt_docs.py', 'mermaid', ['--kind', 'classes']),
  generatorTool('docs', 'docs.imports', 'Mermaid Import Diagram', 'Which module imports which, as a Mermaid diagram.', 'pt_docs.py', 'mermaid', ['--kind', 'imports']),
  helperTool('docs', 'docs.coverage', 'Documentation Coverage', 'Share of public items with docstrings, per file.', 'pt_docs.py', 'coverage'),
];
