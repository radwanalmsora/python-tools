import { ToolDef } from '../core/types';
import { intelligenceTools, securityTools } from './analysis';
import { environmentTools } from './environments';
import { packageTools } from './packages';
import { aiTools, settingsTools } from './ai';
import { qualityTools } from './quality';
import { debuggingTools } from './debugging';
import { testingTools } from './testing';
import { performanceTools } from './performance';
import { gitTools } from './git';
import { docsTools } from './docs';
import { generatorTools } from './generator';
import { playgroundTools } from './playground';
import { automationTools } from './automation';
import { databaseTools } from './database';
import { webTools } from './web';
import { dataTools } from './data';
import { mlTools } from './aiml';

export function buildTools(): ToolDef[] {
  const all = [...intelligenceTools, ...qualityTools, ...debuggingTools, ...environmentTools, ...packageTools, ...securityTools, ...testingTools, ...performanceTools, ...gitTools, ...docsTools, ...generatorTools, ...playgroundTools, ...automationTools, ...databaseTools, ...webTools, ...dataTools, ...mlTools, ...aiTools, ...settingsTools];
  const seen = new Set<string>();
  for (const t of all) {
    if (seen.has(t.id)) { throw new Error(`Duplicate tool id: ${t.id}`); }
    seen.add(t.id);
  }
  return all;
}
