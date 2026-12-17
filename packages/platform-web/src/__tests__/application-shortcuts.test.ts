import {expect,it} from 'vitest';
import type {HomeItemRef} from '@ontomato/contracts/platform-home';
import {agentBuilderShortcut, nextRailEntryOrigin, railCurrentAgent, railEntries, readRailEntryOrigin, readTemporaryRailItems, rememberRailEntryOrigin, rememberTemporaryRailItem, reorderFavorites} from '../application-shortcuts';
import {railApp, type PlatformAppDeclaration} from '../apps';
import {catalogPartition} from '../native-layouts';
import {appDeclarations} from '../partition';
import {catalogFixture, closedAccess, generatedNavigation} from './fixtures';
import {panelEntryApplication, useApplicationCatalog} from '../catalog';
import {platformRoutes} from '@ontomato/platform-shell/routes';

const app = (id: string, rail: PlatformAppDeclaration['rail']): PlatformAppDeclaration =>
  ({id, label: id, icon: 'pages', category: 'business', prefix: '/' + id, openAddress: '/' + id, rail});
const application = (id: string): HomeItemRef => ({kind: 'application', id});
const agentRef = (id: string): HomeItemRef => ({kind: 'agent', id});
const ids = (entries: ReturnType<typeof railEntries>, section: string) =>
  entries.filter(entry => entry.section === section).map(entry => entry.kind === 'application' ? entry.app.id : entry.agent.id);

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
  expect([...new Set(entries.map(entry => entry.section))]).toEqual(['top', 'applications', 'agents', 'apps', 'bottom']);
  // `dashboards` is named by neither, so it is not in the rail; `ontology` and `home` keep only their fixed place.
  expect(ids(entries, 'applications')).toEqual(['schedules', 'app-x']);
  expect(ids(entries, 'agents')).toEqual(['a-2', 'a-1']);
  // The builders and ontology and operations share one tools section, the builders first.
  expect(ids(entries, 'apps')).toEqual(['agent-builder', 'app-builder', 'ontology']);
  expect(ids(entries, 'top')).toEqual(['home']);
  expect(entries.filter(entry => entry.personal).map(entry => entry.kind === 'application' ? entry.app.id : entry.agent.id))
    .toEqual(['app-x', 'a-1']);
});

it('shows one temporary row at the end of each group, replacing it with the current off-rail one and keeping it elsewhere', () => {
  const apps = [
    app('home', 'top'), app('default-app', 'shortcuts'), app('my-app', 'shortcuts'),
    app('temp-a', 'shortcuts'), app('temp-b', 'shortcuts'),
  ];
  const agents = [
    {id: 'a-default', name: 'Default agent', icon: null},
    {id: 'a-mine', name: 'My agent', icon: null},
    {id: 'a-temp', name: 'Temporary agent', icon: null},
  ];
  const facts = {
    apps,
    agents,
    defaults: [application('default-app'), agentRef('a-default')],
    favorites: [application('my-app'), agentRef('a-mine')],
  };
  const entries = railEntries({
    ...facts,
    temporary: {application: 'temp-a', agent: 'a-temp'},
    current: {applicationId: 'temp-a', agentId: 'a-temp'},
  });
  expect(ids(entries, 'applications')).toEqual(['default-app', 'my-app', 'temp-a']);
  expect(ids(entries, 'agents')).toEqual(['a-default', 'a-mine', 'a-temp']);
  expect(entries.filter(entry => entry.temporary).map(entry => entry.kind)).toEqual(['application', 'agent']);

  const replaced = railEntries({
    ...facts,
    temporary: {application: 'temp-a'},
    current: {applicationId: 'temp-b'},
  });
  expect(ids(replaced, 'applications')).toEqual(['default-app', 'my-app', 'temp-b']);

  const elsewhere = railEntries({
    ...facts,
    temporary: {application: 'temp-a'},
    current: {applicationId: 'my-app'},
  });
  expect(ids(elsewhere, 'applications')).toEqual(['default-app', 'my-app', 'temp-a']);
});

it('recomputes whether a remembered or current row is temporary instead of duplicating formal rows', () => {
  const apps = [app('home', 'top'), app('temp-a', 'shortcuts'), app('other', 'shortcuts')];
  const facts = {apps, agents: [], defaults: [] as HomeItemRef[], favorites: [] as HomeItemRef[]};

  const formal = railEntries({
    ...facts,
    favorites: [application('temp-a')],
    temporary: {application: 'temp-a'},
    current: {applicationId: 'temp-a'},
  });
  expect(ids(formal, 'applications')).toEqual(['temp-a']);
  expect(formal.some(entry => entry.temporary)).toBe(false);

  const asDefault = railEntries({
    ...facts,
    defaults: [application('temp-a')],
    temporary: {application: 'temp-a'},
    current: {applicationId: 'temp-a'},
  });
  expect(ids(asDefault, 'applications')).toEqual(['temp-a']);
  expect(asDefault.some(entry => entry.temporary)).toBe(false);

  const removedWhileOpen = railEntries({
    ...facts,
    temporary: {application: 'other'},
    current: {applicationId: 'temp-a'},
  });
  expect(ids(removedWhileOpen, 'applications')).toEqual(['temp-a']);
  expect(removedWhileOpen.find(entry => entry.section === 'applications')?.temporary).toBe(true);

  const fixed = railEntries({
    ...facts,
    temporary: {application: 'home'},
    current: {applicationId: 'home'},
  });
  expect(fixed.filter(entry => entry.temporary)).toEqual([]);
});

it('uses the catalog open address for standalone opening rather than the first admitted page', () => {
  const row = railApp({
    id: 'app-open', label: 'Open', icon: 'pages', category: 'business', prefix: '/applications/app-open',
    home: '/applications/app-open/tasks', openAddress: '/applications/app-open', rail: 'shortcuts', allowStandalone: true,
  }, 'applications', false, () => {});
  expect(row.standaloneHref).toContain('#/applications/app-open?standalone=1');
  expect(row.standaloneHref).not.toContain('/applications/app-open/tasks');
});

it('remembers only one temporary row per group in this tab and isolates another login', () => {
  const values = new Map<string, string>();
  const storage = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
  };
  expect(rememberTemporaryRailItem('login-a', 'application', 'app-a', storage)).toEqual({application: 'app-a'});
  expect(rememberTemporaryRailItem('login-a', 'application', 'app-b', storage)).toEqual({application: 'app-b'});
  expect(rememberTemporaryRailItem('login-a', 'agent', 'agent-a', storage)).toEqual({application: 'app-b', agent: 'agent-a'});
  expect(readTemporaryRailItems('login-a', storage)).toEqual({application: 'app-b', agent: 'agent-a'});
  expect(readTemporaryRailItems('login-b', storage)).toEqual({});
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

it('marks what the reader clicked: the agent platform stays marked while its picker switches agents', () => {
  // Opening the agent platform itself (its rail row, or an address without an agent).
  let origin = nextRailEntryOrigin(null, 'agents', null);
  expect(origin).toEqual({ applicationId: 'agents', via: 'application' });
  // The conversation reports whichever agent it opened or the picker switched to; the rail does not follow it.
  expect(railCurrentAgent(origin, 'agents', 'regular')).toBeNull();
  // An agent's rail row or an address naming the agent: that agent is current, and a later switch is followed.
  origin = nextRailEntryOrigin(origin, 'agents', 'analysis');
  expect(origin).toEqual({ applicationId: 'agents', via: 'agent' });
  expect(railCurrentAgent(origin, 'agents', 'analysis')).toBe('analysis');
  expect(railCurrentAgent(origin, 'agents', 'governance')).toBe('governance');
  // The conversation consuming its agent address keeps the origin; leaving the application starts a new one.
  expect(nextRailEntryOrigin(origin, 'agents', null)).toBe(origin);
  expect(nextRailEntryOrigin(origin, 'dashboards', null)).toEqual({ applicationId: 'dashboards', via: 'application' });
  expect(railCurrentAgent(origin, 'dashboards', 'analysis')).toBeNull();
});

it('remembers the entry origin for the tab and login only', () => {
  const stored = new Map<string, string>();
  const storage = { getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => void stored.set(key, value) };
  rememberRailEntryOrigin('login-a', { applicationId: 'agents', via: 'agent' }, storage);
  expect(readRailEntryOrigin('login-a', storage)).toEqual({ applicationId: 'agents', via: 'agent' });
  expect(readRailEntryOrigin('login-b', storage)).toBeNull();
});
