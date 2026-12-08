import express from 'express';
import { afterEach, expect, it, vi } from 'vitest';
import { createDatagovSyncRouter } from '../datagov-sync';
import type { AuthenticatedRequest } from '../../../utils/request-identity';

const stops: (() => void)[] = [];
afterEach(() => stops.splice(0).forEach(stop => stop()));

async function listen(origin: string, request = vi.fn<typeof fetch>()) {
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req as AuthenticatedRequest, { domainId: 'test-domain', token: req.header('tk') });
    next();
  });
  app.use('/api/datagov-sync', createDatagovSyncRouter(origin, request));
  const server = await new Promise<ReturnType<typeof app.listen>>(resolve => {
    const bound = app.listen(0, '127.0.0.1', () => resolve(bound));
  });
  stops.push(() => { server.close(); server.closeAllConnections(); });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('No listening port');
  return { url: `http://127.0.0.1:${address.port}/api/datagov-sync`, request };
}

it('forwards only the authenticated platform token and returns a non-cacheable receipt', async () => {
  const { url, request } = await listen('http://127.0.0.1:15177');
  request.mockResolvedValueOnce(Response.json({ data: { id: 4, results: [{ success: false }] } }));
  const response = await fetch(`${url}/releases/4`, { headers: { tk: 'platform-session', 'X-Data-Sync-Token': 'untrusted' } });
  expect(response.status).toBe(200);
  expect(response.headers.get('cache-control')).toBe('no-store');
  expect(await response.json()).toEqual({ data: { id: 4, results: [{ success: false }] } });
  expect(request).toHaveBeenCalledWith('http://127.0.0.1:15177/releases/4', expect.objectContaining({ headers: { tk: 'platform-session' }, redirect: 'error' }));
});

it('does not forward caller-controlled project, writes or missing identity', async () => {
  const { url, request } = await listen('http://127.0.0.1:15177');
  expect((await fetch(`${url}/releases?project_id=2`, { headers: { tk: 'platform-session' } })).status).toBe(400);
  expect((await fetch(`${url}/releases`)).status).toBe(401);
  expect((await fetch(`${url}/releases`, { method: 'POST', headers: { tk: 'platform-session' } })).status).toBe(404);
  expect(request).not.toHaveBeenCalled();
});

it('is disabled by default and rejects non-loopback configuration', async () => {
  expect(() => createDatagovSyncRouter('http://example.test:15177')).toThrow();
  const { url, request } = await listen('');
  expect((await fetch(`${url}/releases`)).status).toBe(404);
  expect(request).not.toHaveBeenCalled();
});
