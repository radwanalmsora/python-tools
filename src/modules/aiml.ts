import * as vscode from 'vscode';
import * as fs from 'fs';
import { ToolDef, ToolContext, ToolResult, notice } from '../core/types';
import { HelperOutput } from '../core/python';
import { toResult } from './factory';
import { pickFile } from './pickers';
import { columnsOf } from './data';

const MODEL_EXTS = ['safetensors', 'npy', 'npz', 'pt', 'pth', 'ckpt', 'bin', 'pkl', 'pickle', 'joblib', 'sav', 'keras', 'gguf', 'h5', 'hdf5', 'onnx'];

function withInstallOffer(c: ToolContext, o: HelperOutput): ToolResult {
  const res = toResult(o);
  const tool = o.missing_tool as string | undefined;
  if (tool) {
    res.after = async () => {
      const pick = await vscode.window.showInformationMessage(`Install ${tool} in the active environment?`, 'Install', 'Cancel');
      if (pick !== 'Install') { return; }
      const r = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: `Installing ${tool}...` }, () => c.svc.py.pip(['install', tool]));
      if (r.code === 0) { vscode.window.showInformationMessage(`${tool} installed. Run the tool again.`); } else { vscode.window.showErrorMessage(`Could not install ${tool}.`); }
    };
  }
  return res;
}

function modelTool(id: string, title: string, description: string, view: string): ToolDef {
  return { id, section: 'ai-ml', title, description, run: async (c) => {
    const f = await pickFile(c, MODEL_EXTS, `${title}: choose a model file`, false);
    return f ? toResult(await c.svc.py.helper(c, 'pt_ml.py', 'model', ['--file', f, '--view', view], { needsRoot: false })) : undefined;
  } };
}

export const mlTools: ToolDef[] = [
  { id: 'ml.env', section: 'ai-ml', title: 'ML Environment Checker', description: 'Versions of PyTorch, TensorFlow, scikit-learn, ONNX... and known conflicts.', run: async (c) => toResult(await c.svc.py.helper(c, 'pt_ml.py', 'env', [], { needsRoot: false })) },
  { id: 'ml.gpu', section: 'ai-ml', title: 'GPU and CUDA Checker', description: 'NVIDIA driver, CUDA, PyTorch/TensorFlow GPU visibility and a quick benchmark.', run: async (c) => vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Checking GPU (importing ML libraries can take a while)...' }, async () => toResult(await c.svc.py.helper(c, 'pt_ml.py', 'gpu', [], { needsRoot: false, timeoutMs: 240000 }))) },
  { id: 'ml.dataset', section: 'ai-ml', title: 'Dataset Inspector', description: 'Dataset health for ML: types, gaps, IDs, duplicates and target class balance.', run: async (c) => {
    const f = await pickFile(c, ['csv', 'tsv', 'json', 'jsonl', 'xlsx'], 'Dataset Inspector: choose a dataset'); if (!f) { return undefined; }
    const cols = await columnsOf(c, f);
    const t = await vscode.window.showQuickPick([{ label: '(no target column)', description: '' }, ...cols.map((x) => ({ label: x.name, description: x.type }))], { title: 'Target (label) column' }); if (!t) { return undefined; }
    return toResult(await c.svc.py.helper(c, 'pt_ml.py', 'dataset', ['--file', f, ...(t.label.startsWith('(') ? [] : ['--target', t.label])], { needsRoot: false, timeoutMs: 300000 }));
  } },
  modelTool('ml.model', 'Model File Analyzer', 'Format, tensors, parameters and pickle safety of a model file (never executes it).', 'all'),
  modelTool('ml.size', 'Model Size Analyzer', 'Which tensors take the space, with a bar chart.', 'size'),
  modelTool('ml.shapes', 'Tensor Shape Inspector', 'Names, dtypes and shapes of every tensor in a model or array file.', 'shapes'),
  { id: 'ml.onnx', section: 'ai-ml', title: 'ONNX Model Inspector', description: 'Inputs, outputs, opset and operator counts of an .onnx model (needs the onnx package).', run: async (c) => {
    const f = await pickFile(c, ['onnx'], 'ONNX model'); return f ? withInstallOffer(c, await c.svc.py.helper(c, 'pt_ml.py', 'onnx', ['--file', f], { needsRoot: false })) : undefined;
  } },
  { id: 'ml.bench', section: 'ai-ml', title: 'Model Benchmark', description: 'Inference latency of an .onnx model on random inputs (needs onnxruntime).', run: async (c) => {
    const f = await pickFile(c, ['onnx'], 'ONNX model'); if (!f) { return undefined; }
    return withInstallOffer(c, await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Benchmarking model...' }, () => c.svc.py.helper(c, 'pt_ml.py', 'onnx-bench', ['--file', f, '--runs', '50'], { needsRoot: false, timeoutMs: 600000 })));
  } },
  { id: 'ml.logs', section: 'ai-ml', title: 'Training Log Analyzer', description: 'Loss and accuracy curves from text logs, CSV, JSONL or Hugging Face trainer_state.json; flags overfitting, plateaus and NaNs.', run: async (c) => {
    const f = await pickFile(c, ['log', 'txt', 'csv', 'json', 'jsonl', 'out'], 'Training log', false);
    return f ? toResult(await c.svc.py.helper(c, 'pt_ml.py', 'logs', ['--file', f], { needsRoot: false })) : undefined;
  } },
  { id: 'ml.notebook', section: 'ai-ml', title: 'Notebook Assistant', description: 'Optional AI review of a notebook\'s code cells (asks before sending; needs your key or Ollama).', ai: true, run: async (c): Promise<ToolResult | undefined> => {
    const f = await pickFile(c, ['ipynb'], 'Notebook to review'); if (!f) { return undefined; }
    const nb = JSON.parse(await fs.promises.readFile(f, 'utf8'));
    const code = (nb.cells || []).filter((x: any) => x.cell_type === 'code').map((x: any, i: number) => `# --- cell ${i + 1} ---\n${Array.isArray(x.source) ? x.source.join('') : x.source}`).join('\n\n').slice(0, 60000);
    if (!code.trim()) { return { title: 'Notebook Assistant', summary: 'No code cells', blocks: [notice('info', 'The notebook has no code cells.')] }; }
    const text = await c.svc.ai.ask('You are a senior data scientist and Python engineer. Be accurate and concise. Use Markdown. If unsure, say so.',
      `Review this notebook's code. Summarize what it does, then list bugs, data leakage risks (fit on test data, target in features), reproducibility problems (missing seeds, out-of-order state) and concrete improvements.\n\n\`\`\`python\n${code}\n\`\`\``, `the code cells of ${f.split(/[\\/]/).pop()}`);
    return { title: 'Notebook Assistant', summary: f.split(/[\\/]/).pop(), blocks: [{ t: 'text', text }, notice('info', 'AI output can contain mistakes. Review it before using it.')] };
  } },
];
