import { request as httpRequest } from "node:http";
import { Router } from "express";
import { z } from "zod";
import { wrap } from "../utils/agent-host";
import { type AuthenticatedRequest, refuseAgentExecution, requireDomainId } from "../../utils/request-identity";
import { HttpError } from "../../utils/errors";

const listQuery = z.object({ page: z.string().regex(/^[1-9]\d{0,2}$/).transform(Number).pipe(z.number().max(100)).optional() }).strict();
const detailQuery = z.object({}).strict();
const batchId = z.string().regex(/^[1-9]\d{0,18}$/).refine(value => BigInt(value) < 2n ** 63n);

export type SyncReadRequest = (url: string, init: RequestInit) => Promise<Response>;

function socketRequest(socketPath: string): SyncReadRequest {
  if (!/^\/(?:[A-Za-z0-9_-]+\/)*[A-Za-z0-9_.-]+\.sock$/.test(socketPath))
    throw new Error("DATAGOV_SYNC_READ_SOCKET must name an absolute Unix socket path");
  return (url, init) => new Promise((resolve, reject) => {
    const endpoint = new URL(url);
    const request = httpRequest({ socketPath, path: endpoint.pathname + endpoint.search, method: "GET",
      headers: Object.fromEntries(new Headers(init.headers)), signal: init.signal ?? undefined }, (response) => {
      const chunks: Buffer[] = [];
      let size = 0;
      response.on("data", (chunk: Buffer) => {
        size += chunk.length;
        if (size > 2_000_000) response.destroy(new Error("Synchronization response is too large"));
        else chunks.push(chunk);
      });
      response.on("error", reject);
      response.on("end", () => resolve(new Response(Buffer.concat(chunks), { status: response.statusCode! })));
    });
    request.on("error", reject);
    request.end();
  });
}

/** Optional isolated integration. The owner service rechecks current platform admission and maps domain to project. */
export function createDatagovSyncReader(origin = process.env.DATAGOV_SYNC_READ_ORIGIN, request: SyncReadRequest = fetch,
  socketPath = process.env.DATAGOV_SYNC_READ_SOCKET) {
  if (!origin && !socketPath) return undefined;
  if (origin && socketPath) throw new Error("Configure only one synchronization read transport");
  const upstream = new URL(origin ?? "http://127.0.0.1:15177");
  if (upstream.protocol !== "http:" || upstream.hostname !== "127.0.0.1" || !upstream.port || upstream.href !== `${upstream.origin}/`)
    throw new Error("DATAGOV_SYNC_READ_ORIGIN must be a loopback HTTP origin with an explicit port");
  const readRequest = socketPath ? socketRequest(socketPath) : request;

  return async function read(token: string | undefined, path: string) {
    if (!token) throw new HttpError(401, "A platform login session is required");
    let response: Response;
    try {
      response = await readRequest(upstream.origin + path, {
        headers: { tk: token }, redirect: "error", signal: AbortSignal.timeout(25_000),
      });
    } catch {
      throw new HttpError(503, "Synchronization read service unavailable");
    }
    if (!response.ok) {
      const status = response.status;
      if ([400, 401, 403, 404].includes(status)) throw new HttpError(status, "Synchronization read refused");
      throw new HttpError(503, "Synchronization read service unavailable");
    }
    return response.json();
  };
}

export function createDatagovSyncRouter(origin = process.env.DATAGOV_SYNC_READ_ORIGIN, request = fetch) {
  const router = Router();
  const reader = createDatagovSyncReader(origin, request);
  if (!reader) return router;
  function read(req: AuthenticatedRequest, path: string) {
    refuseAgentExecution(req);
    requireDomainId(req);
    return reader!(req.token, path);
  }

  router.get("/releases", wrap(async (req, res) => {
    const { page } = listQuery.parse(req.query);
    const result = await read(req as AuthenticatedRequest, `/releases?page=${page ?? 1}`);
    res.set("Cache-Control", "no-store").json(result);
  }));
  router.get("/releases/:batchId", wrap(async (req, res) => {
    detailQuery.parse(req.query);
    const result = await read(req as AuthenticatedRequest, `/releases/${batchId.parse(req.params.batchId)}`);
    res.set("Cache-Control", "no-store").json(result);
  }));
  return router;
}
