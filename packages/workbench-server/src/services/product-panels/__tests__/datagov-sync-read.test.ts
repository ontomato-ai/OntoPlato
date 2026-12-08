import { afterEach, expect, it, vi } from 'vitest';
import { datagovSyncRead } from '../datagov-sync-read';
import { platformReadResultShapes } from '@ontomato/contracts/platform-object-types';
import { prepareProjectionDataRead, projectionDataReadOutcome } from '../data-reads';
import { productProjectionInputSchema, type ProductProjection } from '@ontomato/contracts/product-panels';
import { readFileSync } from 'node:fs';
import type { RegisteredDataReadContext } from '../registered-data-read';

const base = {
  owner: { domainId: 'fixture-domain', userId: 'reader' },
  entryApplication: { applicationId: 'app-datagov-workbench' },
  credentials: { token: 'fixture-platform-session' },
  params: { request: '/releases?page=1' },
} as RegisteredDataReadContext;

afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

it('resolves the authored request through the projection input, not an undeclared runtime parameter', async () => {
  const file = new URL('../../../../../../applications/data-governance/projections/78bed5a0-e5bb-40bf-b492-7160512135d0.json', import.meta.url);
  const projection = productProjectionInputSchema.parse(JSON.parse(readFileSync(file, 'utf8'))) as ProductProjection;
  const place = { projection, member: { target: { projectionId: '78bed5a0-e5bb-40bf-b492-7160512135d0' } }, slot: 'syncRecords' };
  const decoded = await prepareProjectionDataRead(base.credentials, place, 'records', { request: '/releases/2' });
  expect(decoded.params).toEqual({ request: '/releases/2' });
  await expect(prepareProjectionDataRead(base.credentials, place, 'records', {})).rejects.toMatchObject({ status: 400 });
});

it('scopes reads to the live governance application before any upstream call', async () => {
  const fetch = vi.fn(); vi.stubGlobal('fetch', fetch);
  await expect(datagovSyncRead.plan({ ...base, entryApplication: undefined })).rejects.toMatchObject({ status: 403 });
  await expect(datagovSyncRead.plan({ ...base, credentials: { ...base.credentials, executionKind: 'preview' } })).rejects.toMatchObject({ status: 403 });
  await expect(datagovSyncRead.plan({ ...base, credentials: { ...base.credentials, headers: { 'X-Ontomato-Agent-Execution': 'fixture' } } })).rejects.toMatchObject({ status: 403 });
  await expect(datagovSyncRead.plan({ ...base, params: { request: '/releases?page=1&project_id=2' } })).rejects.toMatchObject({ status: 400 });
  expect(fetch).not.toHaveBeenCalled();
});

it('binds the reader result to the registered record', async () => {
  vi.stubEnv('DATAGOV_SYNC_READ_ORIGIN', 'http://127.0.0.1:15177');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ data: { items: [], total: 0 } })));
  const plan = await datagovSyncRead.plan(base);
  expect(plan.reads).toEqual([{}]);
  const result = projectionDataReadOutcome(platformReadResultShapes.get('panelRecord')!,
    await plan.present([{ status: 'ready', payload: null }], base));
  expect(result).toMatchObject({ status: 'ready', value: {
    primaryKey: 'app-datagov-workbench', fields: { data: { kind: 'json', value: { items: [], total: 0 } } },
  } });
});
