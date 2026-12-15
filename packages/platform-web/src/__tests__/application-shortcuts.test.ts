import {expect,it} from 'vitest';
import type {CatalogApplication} from '@ontomato/contracts/platform-identity';
import type {HomeItemRef} from '@ontomato/contracts/platform-home';
import {agentBuilderShortcut, railEntries, reorderFavorites} from '../application-shortcuts';
import type {PlatformAppDeclaration} from '../apps';
import {catalogPartition} from '../native-layouts';
import {appDeclarations} from '../partition';
import {catalogFixture, closedAccess, generatedNavigation} from './fixtures';
import {panelEntryApplication, useApplicationCatalog} from '../catalog';
import {platformRoutes} from '@ontomato/platform-shell/routes';

const app = (id: string, rail: PlatformAppDeclaration['rail']): PlatformAppDeclaration =>
  ({id, label: id, icon: 'pages', category: 'business', prefix: '/' + id, rail});
const application = (id: string): HomeItemRef => ({kind: 'application', id});
const agentRef = (id: string): HomeItemRef => ({kind: 'agent', id});
const ids = (entries: ReturnType<typeof railEntries>, section: string) =>
  entries.filter(entry => entry.section === section).map(entry => entry.kind === 'application' ? entry.app.id : entry.agent.id);

it('places only the platform\'s own applications by their catalog position; every other application waits for defaults or favorites', () => {
  const catalog = catalogFixture();
  const seed = catalog[0]!;
  const published = {...seed, id: 'app-panel', kind: 'product' as const, rail: 'apps' as const, releaseId: null,
    entry: {path: '/panel', renderer: 'panels'}} satisfies CatalogApplication;
  const connected = {...seed, id: 'app-connected', kind: 'connected' as const, rail: 'top' as const} satisfies CatalogApplication;
  const native = {...seed, id: 'app-native', kind: 'native' as const, rail: 'builders' as const} satisfies CatalogApplication;
  const placed = new Map(catalogPartition([...catalog, published, connected, native], 'en').map(part => [part.id, part.rail]));
  expect(placed.get('app-panel')).toBe('shortcuts');
  expect(placed.get('app-connected')).toBe('shortcuts');
  expect(placed.get('app-native')).toBe('builders');
});

it('lists the domain defaults before the reader\'s favorites, skipping what is fixed, repeated or unavailable', () => {
  const apps = [
    app('home', 'top'), app('dashboards', 'shortcuts'), app('schedules', 'shortcuts'), app('app-x', 'shortcuts'),
    app('agent-builder', 'builders'), app('app-builder', 'builders'), app('ontology', 'apps'), app('settings', 'bottom'),
  ];
  const agents = [{id: 'a-1', name: 'Analyst', icon: null}, {id: 'a-2', name: 'Writer', icon: null}];
  const entries = railEntries({
    apps,
    agents,
    defaults: [application('schedules'), agentRef('a-2'), application('ontology'), application('gone')],
    favorites: [application('app-x'), application('schedules'), agentRef('a-1'), agentRef('a-2'), agentRef('a-disabled'), application('home')],
  });
  expect([...new Set(entries.map(entry => entry.section))]).toEqual(['top', 'applications', 'agents', 'builders', 'apps', 'bottom']);
  // `dashboards` is named by neither, so it is not in the rail; `ontology` and `home` keep only their fixed place.
  expect(ids(entries, 'applications')).toEqual(['schedules', 'app-x']);
  expect(ids(entries, 'agents')).toEqual(['a-2', 'a-1']);
  expect(ids(entries, 'apps')).toEqual(['ontology']);
  expect(ids(entries, 'top')).toEqual(['home']);
  expect(entries.filter(entry => entry.personal).map(entry => entry.kind === 'application' ? entry.app.id : entry.agent.id))
    .toEqual(['app-x', 'a-1']);
});

it('reorders the dragged kind among the slots it held, leaving every other favorite in place', () => {
  const favorites = [application('a'), agentRef('x'), application('hidden'), application('b'), agentRef('y'), application('c')];
  expect(reorderFavorites(favorites, 'application', ['c', 'a', 'b'])).toEqual([
    application('c'), agentRef('x'), application('hidden'), application('a'), agentRef('y'), application('b'),
  ]);
  expect(reorderFavorites(favorites, 'agent', ['y', 'x'])).toEqual([
    application('a'), agentRef('y'), application('hidden'), application('b'), agentRef('x'), application('c'),
  ]);
});

it('offers the agent builder only to a reader who may open the agent settings', () => {
  const catalog = catalogFixture();
  const apps = appDeclarations(generatedNavigation(), closedAccess(['analysis-agent']), catalogPartition(catalog, 'en'), key => key);
  const applications = useApplicationCatalog().applications;
  const before = applications.value;
  const shortcut = () => agentBuilderShortcut(apps, panelEntryApplication(platformRoutes.agents.path) === 'agents', 'Agent Builder');
  applications.value = catalog;
  expect(shortcut()?.home).toBe('/agents/settings');
  expect(shortcut()?.rail).toBe('builders');
  applications.value = catalog.map(app => app.id === 'agents' ? { ...app, panelUses: [] } : app);
  expect(shortcut()).toBeUndefined();
  applications.value = before;
});
