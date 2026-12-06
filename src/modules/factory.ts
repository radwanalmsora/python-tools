import { ToolDef, ToolResult } from '../core/types';
import { HelperOutput } from '../core/python';
import { offerSave } from '../core/util';

export function toResult(o: HelperOutput): ToolResult {
  return { title: o.title, summary: o.summary, blocks: o.blocks, metrics: o.metrics };
}

/** A tool that simply runs one helper command and shows its blocks. */
export function helperTool(section: string, id: string, title: string, description: string, script: string, command: string, extra: string[] = [], needsRoot = true): ToolDef {
  return {
    id, section, title, description,
    run: async (c) => toResult(await c.svc.py.helper(c, script, command, extra, { needsRoot })),
  };
}

/** Like helperTool, but offers to save the generated `content` as `filename` afterwards. */
export function generatorTool(section: string, id: string, title: string, description: string, script: string, command: string, extra: string[] = []): ToolDef {
  return {
    id, section, title, description,
    run: async (c) => {
      const o = await c.svc.py.helper(c, script, command, extra);
      const res = toResult(o);
      const content = String(o.content || '');
      if (content.trim() && o.filename) { res.after = () => offerSave(c.root, String(o.filename), content); }
      return res;
    },
  };
}
