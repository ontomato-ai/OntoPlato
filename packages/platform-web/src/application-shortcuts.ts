import type { HomeItemRef } from '@ontomato/contracts/platform-home';
import type { PlatformRailSection } from '@ontomato/platform-shell';
import { platformRoutes } from '@ontomato/platform-shell/routes';
import type { PlatformAppDeclaration } from './apps';

export function agentBuilderShortcut(apps: readonly PlatformAppDeclaration[], opensAgentSettings: boolean, label: string): PlatformAppDeclaration | undefined {
  const path = platformRoutes.agents.path;
  const agents = apps.find(app => app.id === 'agents');
  if (!agents || !opensAgentSettings) return;
  return { id: 'agent-builder', label, icon: 'agent-builder', rail: 'builders', category: 'build', prefix: path, home: path, allowStandalone: agents.allowStandalone };
}

/** An agent of the agent platform the reader may talk to, as the rail shows it. */
export interface RailAgent {
  id: string;
  name: string;
  /** The agent's stored avatar (icon key and swatch), or null for the default one. */
  icon: string | null;
}

/** One row of the rail: where it sits, and whether the reader put it there (a favorite) rather than the platform or the domain. */
export type RailEntry =
  | { kind: 'application'; app: PlatformAppDeclaration; section: PlatformRailSection; personal: boolean }
  | { kind: 'agent'; agent: RailAgent; section: 'agents'; personal: boolean };

/**
 * The rail, top to bottom: the platform's navigation, then the applications and the agents (the domain's defaults
 * first, the reader's own favorites after them), the builders, ontology and operations, and the settings at the foot.
 *
 * Applications with a fixed place come from the catalog's rail position; every other application and every agent is
 * shown only because the domain's defaults or the reader's favorites name it. A reference the reader cannot open (not in
 * the catalog the reader was given, or not among the agents they may use) is skipped, and a favorite already shown by
 * the defaults or by a fixed place is not repeated.
 */
export function railEntries(input: {
  apps: readonly PlatformAppDeclaration[];
  agents: readonly RailAgent[];
  defaults: readonly HomeItemRef[];
  favorites: readonly HomeItemRef[];
}): RailEntry[] {
  const fixed = (rail: PlatformAppDeclaration['rail'], section: PlatformRailSection): RailEntry[] =>
    input.apps.filter(app => app.rail === rail).map(app => ({ kind: 'application', app, section, personal: false }));
  const shortcuts = new Map(input.apps.filter(app => app.rail === 'shortcuts').map(app => [app.id, app]));
  const agents = new Map(input.agents.map(agent => [agent.id, agent]));
  const defaults = new Set(input.defaults.map(item => `${item.kind}:${item.id}`));
  const placed = [
    ...input.defaults.map(item => ({ item, personal: false })),
    ...input.favorites.filter(item => !defaults.has(`${item.kind}:${item.id}`)).map(item => ({ item, personal: true })),
  ];
  const applications = placed.flatMap(({ item, personal }): RailEntry[] => {
    const app = item.kind === 'application' ? shortcuts.get(item.id) : undefined;
    return app ? [{ kind: 'application', app, section: 'applications', personal }] : [];
  });
  const agentRows = placed.flatMap(({ item, personal }): RailEntry[] => {
    const agent = item.kind === 'agent' ? agents.get(item.id) : undefined;
    return agent ? [{ kind: 'agent', agent, section: 'agents', personal }] : [];
  });
  return [
    ...fixed('top', 'top'),
    ...applications,
    ...agentRows,
    ...fixed('builders', 'builders'),
    ...fixed('apps', 'apps'),
    ...fixed('bottom', 'bottom'),
  ];
}

/**
 * The reader's favorites after they dragged one kind of them into a new order in the rail. Only the items the rail
 * showed in that section move among the slots they held; every other favorite (another kind, one a default already
 * shows, one the reader cannot open now) keeps its place, so the whole list can be written back without losing any.
 */
export function reorderFavorites(
  favorites: readonly HomeItemRef[],
  kind: HomeItemRef['kind'],
  ordered: readonly string[],
): HomeItemRef[] {
  const moved = new Set(ordered);
  const queue = [...ordered];
  return favorites.map(item => (item.kind === kind && moved.has(item.id) ? { kind, id: queue.shift()! } as HomeItemRef : item));
}
