import type { HomeItemRef } from '@ontomato/contracts/platform-home';
import type { PlatformRailSection } from '@ontomato/platform-shell';
import { platformRoutes } from '@ontomato/platform-shell/routes';
import type { PlatformAppDeclaration } from './apps';

export function agentBuilderShortcut(apps: readonly PlatformAppDeclaration[], opensAgentSettings: boolean, label: string): PlatformAppDeclaration | undefined {
  const path = platformRoutes.agents.path;
  const agents = apps.find(app => app.id === 'agents');
  if (!agents || !opensAgentSettings) return;
  return {
    id: 'agent-builder',
    label,
    icon: 'agent-builder',
    rail: 'builders',
    category: 'build',
    prefix: path,
    home: path,
    openAddress: path,
    allowStandalone: agents.allowStandalone,
  };
}

/** An agent of the agent platform the reader may talk to, as the rail shows it. */
export interface RailAgent {
  id: string;
  name: string;
  /** The agent's stored avatar (icon key and swatch), or null for the default one. */
  icon: string | null;
  /** Where the agent opens on its own (`agentOpenAddress`), when its application may be opened standalone. */
  standaloneAddress?: string;
}

/** One row of the rail: where it sits, and whether the reader put it there (a favorite) rather than the platform or the domain. */
export type RailEntry =
  | { kind: 'application'; app: PlatformAppDeclaration; section: PlatformRailSection; personal: boolean; temporary?: boolean }
  | { kind: 'agent'; agent: RailAgent; section: 'agents'; personal: boolean; temporary?: boolean };

/** The tab's remembered temporary rows, one in the applications section and one in the agents section. */
export interface RailTemporaryItems {
  application?: string;
  agent?: string;
}

interface RailAssemblyFacts {
  apps: readonly PlatformAppDeclaration[];
  agents: readonly RailAgent[];
  defaults: readonly HomeItemRef[];
  favorites: readonly HomeItemRef[];
}

const itemKey = (item: HomeItemRef) => `${item.kind}:${item.id}`;
const hasItem = (items: readonly HomeItemRef[], key: string) => items.some(item => itemKey(item) === key);

/**
 * Whether an application or agent is eligible for the temporary row: it can be shown through the shortcuts catalog or
 * the agent list, and no fixed place, domain default or favorite already puts it on the rail.
 */
export function canUseAsTemporaryRailItem(input: RailAssemblyFacts, item: HomeItemRef): boolean {
  const key = itemKey(item);
  if (hasItem(input.defaults, key) || hasItem(input.favorites, key)) return false;
  if (item.kind === 'application') {
    return input.apps.some(app => app.id === item.id && app.rail === 'shortcuts');
  }
  return input.agents.some(agent => agent.id === item.id);
}

const TEMPORARY_RAIL_KEY = 'ontomato.platform.railTemporary';
type TemporaryStorage = Pick<Storage, 'getItem' | 'setItem'>;

function defaultTemporaryStorage(): TemporaryStorage | undefined {
  try {
    return typeof window === 'undefined' ? undefined : window.sessionStorage;
  } catch {
    return undefined;
  }
}

/** A fingerprint of the sign-in credential, not the credential itself: a reload keeps the tab's rows, a new login does not. */
export function railTemporaryOwner(credential: string | null): string {
  if (!credential) return 'anonymous';
  let hash = 2166136261;
  for (let index = 0; index < credential.length; index += 1) {
    hash ^= credential.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `${credential.length.toString(36)}-${(hash >>> 0).toString(36)}`;
}

/** The tab's remembered temporary rows for this login; malformed or another login's state counts as none. */
export function readTemporaryRailItems(owner: string, storage: TemporaryStorage | undefined = defaultTemporaryStorage()): RailTemporaryItems {
  if (!storage) return {};
  try {
    const raw = storage.getItem(TEMPORARY_RAIL_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Partial<RailTemporaryItems & { owner: unknown }>;
    if (parsed.owner !== owner) return {};
    return {
      ...(typeof parsed.application === 'string' && parsed.application ? { application: parsed.application } : {}),
      ...(typeof parsed.agent === 'string' && parsed.agent ? { agent: parsed.agent } : {}),
    };
  } catch {
    return {};
  }
}

/** Replaces the temporary row of one kind in this tab and returns the whole remembered pair. */
export function rememberTemporaryRailItem(
  owner: string,
  kind: HomeItemRef['kind'],
  id: string,
  storage: TemporaryStorage | undefined = defaultTemporaryStorage(),
): RailTemporaryItems {
  const next = { ...readTemporaryRailItems(owner, storage), [kind]: id };
  try {
    storage?.setItem(TEMPORARY_RAIL_KEY, JSON.stringify({ owner, ...next }));
  } catch {
    // Temporary rows are a convenience of this tab; losing them must not interrupt navigation.
  }
  return next;
}

/**
 * How the reader came into the application they are in: through the application itself (its rail row, or an address
 * without an agent), or through one of its agents (an agent's rail row, or an address naming the agent). The rail marks
 * what the reader clicked: the application stays marked while its own agent picker switches agents, and an agent the
 * reader came in through is marked, followed when the conversation switches to another one.
 */
export interface RailEntryOrigin {
  applicationId: string;
  via: 'application' | 'agent';
}

const ENTRY_ORIGIN_KEY = 'ontomato.platform.railEntryOrigin';

/** The tab's remembered entry origin for this login; another login's, or a malformed one, counts as none. */
export function readRailEntryOrigin(owner: string, storage: TemporaryStorage | undefined = defaultTemporaryStorage()): RailEntryOrigin | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(ENTRY_ORIGIN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<RailEntryOrigin & { owner: unknown }>;
    if (parsed.owner !== owner || typeof parsed.applicationId !== 'string' || !parsed.applicationId) return null;
    return parsed.via === 'agent' || parsed.via === 'application' ? { applicationId: parsed.applicationId, via: parsed.via } : null;
  } catch {
    return null;
  }
}

/** Remembers how the reader came into an application, for this tab. */
export function rememberRailEntryOrigin(
  owner: string,
  origin: RailEntryOrigin,
  storage: TemporaryStorage | undefined = defaultTemporaryStorage(),
): RailEntryOrigin {
  try {
    storage?.setItem(ENTRY_ORIGIN_KEY, JSON.stringify({ owner, ...origin }));
  } catch {
    // Like the temporary rows, the origin is a convenience of this tab; losing it must not interrupt navigation.
  }
  return origin;
}

/**
 * The origin after the address changed: a rail click already said how the reader came in; otherwise entering another
 * application starts a new origin from the address (an agent named in it means the reader came in through that agent),
 * and moving within the same application keeps the origin, so a conversation consuming its agent address changes nothing.
 */
export function nextRailEntryOrigin(
  previous: RailEntryOrigin | null,
  applicationId: string | null,
  addressAgentId: string | null,
): RailEntryOrigin | null {
  if (!applicationId) return null;
  if (addressAgentId) return { applicationId, via: 'agent' };
  if (previous?.applicationId === applicationId) return previous;
  return { applicationId, via: 'application' };
}

/** The agent the rail treats as current: only the one the reader came in through, or switched to after coming in that way. */
export function railCurrentAgent(origin: RailEntryOrigin | null, applicationId: string | null, agentId: string | null): string | null {
  return agentId && origin?.via === 'agent' && origin.applicationId === applicationId ? agentId : null;
}

/**
 * The rail, top to bottom: the platform's navigation, then the applications and the agents (the domain's defaults
 * first, the reader's own favorites after them, and one temporary row at the end when something open is not on the
 * rail), the tools (the builders, then ontology and operations), and the settings at the foot.
 *
 * Applications with a fixed place come from the catalog's rail position; every other application and every agent is
 * shown only because the domain's defaults or the reader's favorites name it. A reference the reader cannot open (not in
 * the catalog the reader was given, or not among the agents they may use) is skipped, and a favorite already shown by
 * the defaults or by a fixed place is not repeated. A remembered or currently open temporary item follows the same rule
 * anew on every assembly: once a fixed place, default or favorite shows it, it is no longer temporary.
 */
export function railEntries(input: RailAssemblyFacts & {
  temporary?: RailTemporaryItems;
  current?: { applicationId?: string | null; agentId?: string | null };
}): RailEntry[] {
  const fixed = (rail: PlatformAppDeclaration['rail'], section: PlatformRailSection): RailEntry[] =>
    input.apps.filter(app => app.rail === rail).map(app => ({ kind: 'application', app, section, personal: false }));
  const shortcuts = new Map(input.apps.filter(app => app.rail === 'shortcuts').map(app => [app.id, app]));
  const agents = new Map(input.agents.map(agent => [agent.id, agent]));
  const defaults = new Set(input.defaults.map(item => itemKey(item)));
  const placed = [
    ...input.defaults.map(item => ({ item, personal: false })),
    ...input.favorites.filter(item => !defaults.has(itemKey(item))).map(item => ({ item, personal: true })),
  ];
  const applications = placed.flatMap(({ item, personal }): RailEntry[] => {
    const app = item.kind === 'application' ? shortcuts.get(item.id) : undefined;
    return app ? [{ kind: 'application', app, section: 'applications', personal }] : [];
  });
  const agentRows = placed.flatMap(({ item, personal }): RailEntry[] => {
    const agent = item.kind === 'agent' ? agents.get(item.id) : undefined;
    return agent ? [{ kind: 'agent', agent, section: 'agents', personal }] : [];
  });
  const temporaryApplicationId = [input.current?.applicationId, input.temporary?.application]
    .find((id): id is string => Boolean(id && canUseAsTemporaryRailItem(input, { kind: 'application', id })));
  const temporaryApplication = temporaryApplicationId ? shortcuts.get(temporaryApplicationId) : undefined;
  if (temporaryApplication) {
    applications.push({ kind: 'application', app: temporaryApplication, section: 'applications', personal: false, temporary: true });
  }
  const temporaryAgentId = [input.current?.agentId, input.temporary?.agent]
    .find((id): id is string => Boolean(id && canUseAsTemporaryRailItem(input, { kind: 'agent', id })));
  const temporaryAgent = temporaryAgentId ? agents.get(temporaryAgentId) : undefined;
  if (temporaryAgent) {
    agentRows.push({ kind: 'agent', agent: temporaryAgent, section: 'agents', personal: false, temporary: true });
  }
  return [
    ...fixed('top', 'top'),
    ...applications,
    ...agentRows,
    ...fixed('builders', 'apps'),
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
