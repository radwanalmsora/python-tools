import * as path from 'path';
import { Overview, Services } from './core/types';

export async function computeOverview(svc: Services): Promise<Overview> {
  const root = svc.py.workspaceRoot();
  const base: Overview = { ts: Date.now(), workspace: root ? path.basename(root) : 'No folder open', pythonVersion: '-', interpreter: '', envLabel: '-', packages: null, metrics: null };
  try {
    const interp = await svc.py.require();
    base.pythonVersion = interp.version;
    base.interpreter = interp.cmd;
    const venv = await svc.py.isVirtual(interp);
    base.envLabel = venv ? path.basename(path.dirname(path.dirname(interp.cmd))) || 'venv' : 'system';
    try {
      const c = await svc.py.helper(undefined, 'pt_packages.py', 'count', [], { needsRoot: false, timeoutMs: 60000 });
      base.packages = Number(c.count);
    } catch { /* packages count is optional */ }
    if (root) {
      const h = await svc.py.helper(undefined, 'pt_analyzer.py', 'health');
      base.metrics = h.metrics || null;
      const s = base.metrics && base.metrics.scores;
      if (s) { await svc.state.addScore({ ts: Date.now(), health: s.health, quality: s.quality, security: s.security, performance: s.performance }); }
    }
  } catch (e) {
    base.error = e instanceof Error ? e.message : String(e);
  }
  svc.state.setOverview(base);
  return base;
}
