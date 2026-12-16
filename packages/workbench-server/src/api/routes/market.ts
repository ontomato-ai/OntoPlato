import { Router, type NextFunction, type Request, type RequestHandler, type Response } from "express";
import multer from "multer";
import { PANEL_UPLOAD_MAX_FILES } from "@ontomato/contracts/panel-upload";
import { boundedMultipartSelection } from "../utils/bounded-multipart";
import { z } from "zod";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import {
  MARKET_ROUTES, marketApplyRequestSchema, marketApplySourceRequestSchema, marketCatalogPlanRequestSchema,
  marketIdSchema, marketKindSchema, marketSourceLevelSchema,
} from "@ontomato/contracts/market";
import {
  applyMarketFromSource, browseMarketCatalog, computeMarketCatalogPlan, downloadMarketBundle,
  preflightMarketFromSource, readMarketCatalogEntry, readMarketCatalogVersions, readMarketSources,
} from "../../services/market/catalog";
import {
  applyMarket, inspectMarketArchives, marketError, preflightMarket, preflightMarketUninstall,
  readMarketInventory, uninstallFromMarket, type MarketCaller,
} from "../../services/market/use-cases";
import { MARKET_PACKAGE_BYTE_LIMIT } from "../../services/market/manifest";
import { buildAttachmentContentDisposition } from "../utils/http";
import { HttpError } from "../../utils/errors";
import { credentialsFromRequest, refuseAgentExecution, type AuthenticatedRequest } from "../../utils/request-identity";

const instanceIdSchema = z.string().uuid();
const upload = boundedMultipartSelection("packages", MARKET_PACKAGE_BYTE_LIMIT, PANEL_UPLOAD_MAX_FILES, 1);

export function rejectMarketPreview(req: Request, _res: Response, next: NextFunction) {
  if (req.header(EXECUTION_CONTEXT_HEADER) !== undefined) {
    next(new HttpError(422, "Market management is unavailable in preview", "BUILD_TEST_UNSUPPORTED"));
    return;
  }
  next();
}

function decodeUpload(req: Request, res: Response, next: NextFunction) {
  upload(req, res, error => {
    if (error instanceof multer.MulterError) {
      const tooLarge = error.code === "LIMIT_FILE_SIZE" || error.code === "LIMIT_FILE_COUNT";
      next(new HttpError(tooLarge ? 413 : 400, error.message, "INVALID_REQUEST"));
      return;
    }
    next(error);
  });
}

function changeRequest(request: Request) {
  if (typeof request.body?.request !== "string" || !Array.isArray(request.files) || !request.files.length) {
    throw new HttpError(400, "Supply a request and one or more market ZIP packages", "INVALID_REQUEST");
  }
  let json: unknown;
  try { json = JSON.parse(request.body.request); }
  catch { throw new HttpError(400, "Market request must be JSON", "INVALID_REQUEST"); }
  const input = marketApplyRequestSchema.safeParse(json);
  if (!input.success) throw new HttpError(400, input.error.message, "INVALID_REQUEST");
  return { input: input.data, files: request.files.map(file => file.buffer) };
}

function requireInstance(req: Request) {
  const result = instanceIdSchema.safeParse(req.params.instanceId);
  if (!result.success) throw new HttpError(400, "Invalid installation instance ID", "INVALID_REQUEST");
  return result.data;
}

function handle(action: (caller: MarketCaller, req: Request, res: Response) => Promise<void>): RequestHandler {
  return (req, res, next) => {
    const request = req as AuthenticatedRequest;
    void action({ userId: request.userId, credentials: credentialsFromRequest(request) }, req, res)
      .catch(error => {
        const { cause, status, body } = marketError(error);
        if (body.details === undefined) next(cause);
        else res.status(status).json(body);
      });
  };
}

export function createMarketRouter() {
  const router = Router();
  router.use(rejectMarketPreview, (req, _res, next) => {
    refuseAgentExecution(req);
    next();
  });
  router.get(MARKET_ROUTES.installations, handle(async ({ credentials }, _req, res) => {
    res.set("Cache-Control", "no-store").json(await readMarketInventory(credentials));
  }));
  router.get(MARKET_ROUTES.sources, handle(async ({ credentials }, _req, res) => {
    res.set("Cache-Control", "no-store").json({ sources: await readMarketSources(credentials) });
  }));
  router.get(MARKET_ROUTES.catalog, handle(async ({ credentials }, req, res) => {
    const source = marketSourceLevelSchema.safeParse(req.query.source);
    if (!source.success) throw new HttpError(400, "Specify a valid market source", "INVALID_REQUEST");
    const rawKind = typeof req.query.kind === "string" && req.query.kind.length > 0 ? req.query.kind : undefined;
    const kind = rawKind === undefined || rawKind === "all" ? "all" : marketKindSchema.safeParse(rawKind);
    if (kind !== "all" && !kind.success) throw new HttpError(400, "Invalid market package kind", "INVALID_REQUEST");
    const result = await browseMarketCatalog(credentials, {
      source: source.data,
      search: typeof req.query.search === "string" ? req.query.search : undefined,
      kind: kind === "all" ? "all" : kind.data,
      includeArchived: req.query.includeArchived === "true",
    });
    res.set("Cache-Control", "no-store").json(result);
  }));
  router.get(MARKET_ROUTES.catalogEntry, handle(async ({ credentials }, req, res) => {
    const source = marketSourceLevelSchema.safeParse(req.params.source);
    const id = marketIdSchema.safeParse(req.params.id);
    if (!source.success || !id.success) throw new HttpError(400, "Invalid market catalog reference", "INVALID_REQUEST");
    const includeArchived = req.query.includeArchived === "true";
    const version = typeof req.query.version === "string" && req.query.version ? req.query.version : undefined;
    const [detail, versions] = await Promise.all([
      readMarketCatalogEntry(credentials, { source: source.data, id: id.data, version }),
      readMarketCatalogVersions(credentials, { source: source.data, id: id.data, includeArchived }),
    ]);
    const { entry, release, ...meta } = detail;
    res.set("Cache-Control", "no-store").json({
      ...meta,
      id: entry.id,
      kind: entry.kind,
      maintainer: entry.maintainer,
      release: {
        version: release.version, platformRange: release.platformRange, title: release.title,
        description: release.description, provides: release.provides, inputs: release.inputs, archived: release.archived,
      },
      versions: versions.versions.map(({ artifact: _artifact, ...item }) => item),
    });
  }));
  router.post(MARKET_ROUTES.catalogPlan, handle(async ({ credentials }, req, res) => {
    const parsed = marketCatalogPlanRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
    const plan = await computeMarketCatalogPlan(credentials, parsed.data);
    res.set("Cache-Control", "no-store").json({
      ...plan,
      steps: plan.steps.map(({ artifact: _artifact, ...step }) => step),
    });
  }));
  router.post(MARKET_ROUTES.catalogDownload, handle(async ({ credentials }, req, res) => {
    const parsed = marketCatalogPlanRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
    const file = await downloadMarketBundle(credentials, parsed.data);
    res.set({
      "Content-Type": file.mime,
      "Content-Disposition": buildAttachmentContentDisposition(file.suggestedName),
      "Cache-Control": "no-store",
    }).send(file.bytes);
  }));
  router.post(MARKET_ROUTES.catalogPreflight, handle(async (caller, req, res) => {
    const parsed = marketApplySourceRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
    res.set("Cache-Control", "no-store").json(await preflightMarketFromSource(caller, parsed.data));
  }));
  router.post(MARKET_ROUTES.catalogApply, handle(async (caller, req, res) => {
    const parsed = marketApplySourceRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
    res.set("Cache-Control", "no-store").json(await applyMarketFromSource(caller, parsed.data));
  }));
  router.post(MARKET_ROUTES.inspect, decodeUpload, handle(async (caller, req, res) => {
    if (!Array.isArray(req.files) || !req.files.length) throw new HttpError(400, "Supply market packages", "INVALID_REQUEST");
    res.json(await inspectMarketArchives(caller, req.files.map(file => file.buffer)));
  }));
  router.post(MARKET_ROUTES.preflight, decodeUpload, handle(async (caller, req, res) => {
    const { input, files } = changeRequest(req);
    res.json(await preflightMarket(caller, input, files));
  }));
  router.post(MARKET_ROUTES.apply, decodeUpload, handle(async (caller, req, res) => {
    const { input, files } = changeRequest(req);
    res.json(await applyMarket(caller, input, files));
  }));
  router.post(MARKET_ROUTES.uninstallPreflight, handle(async (caller, req, res) => {
    res.json(await preflightMarketUninstall(caller, requireInstance(req)));
  }));
  router.delete(MARKET_ROUTES.uninstall, handle(async (caller, req, res) => {
    res.json(await uninstallFromMarket(caller, requireInstance(req)));
  }));
  return router;
}
