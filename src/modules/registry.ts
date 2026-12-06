import { ToolDef } from '../core/types';
import { intelligenceTools, securityTools } from './analysis';
import { environmentTools } from './environments';
import { packageTools } from './packages';
import { aiTools, settingsTools } from './ai';

export function buildTools(): ToolDef[] {
  const all = [...intelligenceTools, ...environmentTools, ...packageTools, ...securityTools, ...aiTools, ...settingsTools];
  const seen = new Set<string>();
  for (const t of all) {
    if (seen.has(t.id)) { throw new Error(`Duplicate tool id: ${t.id}`); }
    seen.add(t.id);
  }
  return all;
}
