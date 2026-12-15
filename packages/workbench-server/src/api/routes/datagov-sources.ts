import { Router } from "express";
import { z } from "zod";
import { wrap } from "../utils/agent-host";
import { type AuthenticatedRequest, refuseAgentExecution, requireDomainId } from "../../utils/request-identity";
import { backendGet } from "../../utils/backend-client";
import { config } from "../../config/application";
import { HttpError } from "../../utils/errors";

/** Only these adapters may appear in the governance projection; anything else is refused. */
const publicAdapter = /^[a-z][a-z0-9_-]{0,63}$/;

const connection = z.object({ id: z.string().min(1).max(64), adapterType: z.string().regex(publicAdapter) }).strict();

/**
 * Project the domain connection configuration onto identifiers and adapter kinds.
 * The connection object, endpoints and credentials never leave the platform.
 */
export function toSourceCatalog(raw: unknown) {
  const payload = (raw as { data?: unknown } | null)?.data;
  const settings = (payload as { dataAdapter?: unknown; multiDataSource?: { dataSources?: unknown } } | null) ?? {};
  const adapter = settings.dataAdapter;
  if (typeof adapter !== "string" || !publicAdapter.test(adapter)) return [];
  if (adapter !== "multi") return connection.array().parse([{ id: "domain", adapterType: adapter }]);
  const sources = settings.multiDataSource?.dataSources;
  if (!Array.isArray(sources)) throw new HttpError(502, "Invalid multi-source configuration", "SOURCE_CATALOG_INVALID");
  const seen = new Set<string>();
  return sources.map((source: { id?: unknown; adapterType?: unknown }) => {
    if (typeof source?.id !== "string" || !source.id.trim() || seen.has(source.id) || source.adapterType === "multi")
      throw new HttpError(502, "Invalid multi-source entry", "SOURCE_CATALOG_INVALID");
    seen.add(source.id);
    return connection.parse({ id: source.id, adapterType: source.adapterType });
  });
}

/** The governance page reads its connection list through the platform, not through DataGov. */
export function createDatagovSourcesRouter() {
  const router = Router();
  router.get("/", wrap(async (req, res) => {
    const request = req as AuthenticatedRequest;
    refuseAgentExecution(request);
    requireDomainId(request);
    const response = await backendGet("datagov-source-catalog", `${config.dataQuery.baseUrl}/businessConfig/getConfig`, {
      token: request.token, retries: 1,
    });
    let parsed: unknown;
    try { parsed = JSON.parse(response.text); } catch { throw new HttpError(502, "Connection catalogue unavailable", "SOURCE_CATALOG_UNAVAILABLE"); }
    res.set("Cache-Control", "no-store").json({ sources: toSourceCatalog(parsed) });
  }));
  return router;
}
