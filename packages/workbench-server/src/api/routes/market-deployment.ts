import { Router, type NextFunction, type Request, type RequestHandler, type Response } from "express";
import multer from "multer";
import semver from "semver";
import { z } from "zod";
import {
  MARKET_DEPLOYMENT_ROUTES, marketAdoptableKindSchema, marketAdoptRequestSchema,
  marketApplyRequestSchema, marketApplySourceRequestSchema, marketCatalogPlanRequestSchema,
  marketIdSchema, marketKindSchema, marketSourceLevelSchema, marketSourcePreflightRequestSchema,
  type MarketDeploymentSourcesResponse, type MarketKind,
} from "@ontomato/contracts/market";
import { PANEL_UPLOAD_MAX_FILES } from "@ontomato/contracts/panel-upload";
import { readBuildInfo } from "../../content/build-info";
import { adoptMarketAsset, listAdoptableAssets, preflightMarketAdopt } from "../../services/market/adopt";
import {
  applyMarketFromSource, browseMarketCatalog, computeMarketCatalogPlan, downloadMarketBundle,
  listMarketUpgradeCandidates, preflightMarketSource, readMarketCatalogEntry, readMarketCatalogVersions,
} from "../../services/market/catalog";
import { MARKET_PACKAGE_BYTE_LIMIT, marketPlatformCore } from "../../services/market/manifest";
import { marketSourcesAvailability, type MarketSourceFetchDeps } from "../../services/market/sources";
import {
  applyMarket, inspectMarketArchives, marketError, marketReaderAccess, preflightMarket,
  preflightMarketUninstall, readDeploymentMarketInventory, uninstallFromMarket, type MarketCaller,
} from "../../services/market/use-cases";
import { HttpError } from "../../utils/errors";
import { credentialsFromRequest, type AuthenticatedRequest } from "../../utils/request-identity";
import { boundedMultipartSelection } from "../utils/bounded-multipart";
import { buildAttachmentContentDisposition } from "../utils/http";
import { requireDeploymentMaintenance } from "./component-packages";

const instanceIdSchema = z.string().uuid();
const sourceFilterSchema = z.enum(["all", "public", "private"]);
const upload = boundedMultipartSelection("packages", MARKET_PACKAGE_BYTE_LIMIT, PANEL_UPLOAD_MAX_FILES, 1);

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

function optionalUpload(req: Request, res: Response, next: NextFunction) {
  if (req.is("multipart/form-data")) {
    decodeUpload(req, res, next);
    return;
  }
  next();
}

function parseJsonRequestField<T>(req: Request, schema: z.ZodType<T>, missingMessage: string): T {
  const raw = req.is("multipart/form-data") ? req.body?.request : req.body;
  let value: unknown = raw;
  if (req.is("multipart/form-data")) {
    if (typeof raw !== "string") throw new HttpError(400, missingMessage, "INVALID_REQUEST");
    try { value = JSON.parse(raw); }
    catch { throw new HttpError(400, "Market request must be JSON", "INVALID_REQUEST"); }
  }
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
  return parsed.data;
}

function multipartApplyInput(req: Request) {
  if (!Array.isArray(req.files) || !req.files.length) {
    throw new HttpError(400, "Supply a request and one or more market ZIP packages", "INVALID_REQUEST");
  }
  const input = parseJsonRequestField(
    req,
    marketApplyRequestSchema,
    "Supply a request and one or more market ZIP packages",
  );
  return { input, files: req.files.map(file => file.buffer) };
}

function adoptInput(req: Request) {
  const input = parseJsonRequestField(
    req,
    marketAdoptRequestSchema,
    "Supply a JSON request field for adoption",
  );
  const files = Array.isArray(req.files) ? req.files.map(file => file.buffer) : undefined;
  return { input, files };
}

function requireInstance(req: Request) {
  const result = instanceIdSchema.safeParse(req.params.instanceId);
  if (!result.success) throw new HttpError(400, "Invalid installation instance ID", "INVALID_REQUEST");
  return result.data;
}

function requireCatalogParams(req: Request) {
  const source = marketSourceLevelSchema.safeParse(req.params.source);
  if (!source.success) throw new HttpError(400, "Invalid market source", "INVALID_REQUEST");
  const id = marketIdSchema.safeParse(req.params.id);
  if (!id.success) throw new HttpError(400, "Invalid market package identifier", "INVALID_REQUEST");
  return { source: source.data, id: id.data };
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

export function createDeploymentMarketRouter(deps: MarketSourceFetchDeps = {}) {
  const router = Router();
  router.use(requireDeploymentMaintenance);

  router.get(MARKET_DEPLOYMENT_ROUTES.sources, handle(async ({ credentials }, _req, res) => {
    await marketReaderAccess(credentials);
    const { publicConfigured, privateConfigured } = marketSourcesAvailability(deps.env);
    const platformVersion = readBuildInfo().version;
    const response: MarketDeploymentSourcesResponse = {
      publicConfigured,
      privateConfigured,
      platformVersion,
      platformCoreVersion: semver.parse(platformVersion) ? marketPlatformCore(platformVersion) : null,
    };
    res.set("Cache-Control", "no-store").json(response);
  }));

  router.get(MARKET_DEPLOYMENT_ROUTES.catalog, handle(async ({ credentials }, req, res) => {
    const sourceParam = typeof req.query.source === "string" ? req.query.source : "all";
    const source = sourceFilterSchema.safeParse(sourceParam);
    if (!source.success) throw new HttpError(400, "Invalid market source filter", "INVALID_REQUEST");
    const kindParam = typeof req.query.kind === "string" ? req.query.kind : "all";
    const kind = kindParam === "all" ? "all" : marketKindSchema.safeParse(kindParam);
    if (kind !== "all" && !kind.success) throw new HttpError(400, "Invalid market kind filter", "INVALID_REQUEST");
    const includeAllScopes = req.query.includeAllScopes === "true" || req.query.includeAllScopes === "1";
    const result = await browseMarketCatalog(credentials, {
      source: source.data,
      kind: kind === "all" ? "all" : kind.data as MarketKind,
      search: typeof req.query.search === "string" ? req.query.search : undefined,
      deploymentOnly: !includeAllScopes,
    }, deps);
    res.set("Cache-Control", "no-store").json(result);
  }));

  router.get(MARKET_DEPLOYMENT_ROUTES.catalogVersions, handle(async ({ credentials }, req, res) => {
    const ref = requireCatalogParams(req);
    res.set("Cache-Control", "no-store").json(await readMarketCatalogVersions(credentials, ref, deps));
  }));

  router.get(MARKET_DEPLOYMENT_ROUTES.catalogEntry, handle(async ({ credentials }, req, res) => {
    const ref = requireCatalogParams(req);
    const version = typeof req.query.version === "string" ? req.query.version : undefined;
    res.set("Cache-Control", "no-store").json(await readMarketCatalogEntry(credentials, { ...ref, version }, deps));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.catalogPlan, handle(async ({ credentials }, req, res) => {
    const body = marketCatalogPlanRequestSchema.safeParse({
      scope: "deployment",
      ...(req.body && typeof req.body === "object" ? req.body : {}),
    });
    if (!body.success) throw new HttpError(400, body.error.message, "INVALID_REQUEST");
    res.set("Cache-Control", "no-store").json(await computeMarketCatalogPlan(credentials, body.data, deps));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.downloadBundle, handle(async ({ credentials }, req, res) => {
    const body = marketCatalogPlanRequestSchema.safeParse({
      scope: "deployment",
      ...(req.body && typeof req.body === "object" ? req.body : {}),
    });
    if (!body.success) throw new HttpError(400, body.error.message, "INVALID_REQUEST");
    const { bytes, mime, suggestedName } = await downloadMarketBundle(credentials, body.data, deps);
    res.setHeader("Content-Type", mime);
    res.setHeader("Content-Disposition", buildAttachmentContentDisposition(suggestedName));
    res.setHeader("Cache-Control", "no-store");
    res.send(bytes);
  }));

  router.get(MARKET_DEPLOYMENT_ROUTES.installations, handle(async ({ credentials }, _req, res) => {
    res.set("Cache-Control", "no-store").json(
      await readDeploymentMarketInventory(credentials, { deploymentAuthorized: true }),
    );
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.inspect, decodeUpload, handle(async (caller, req, res) => {
    if (!Array.isArray(req.files) || !req.files.length) {
      throw new HttpError(400, "Supply market packages", "INVALID_REQUEST");
    }
    res.json(await inspectMarketArchives(caller, req.files.map(file => file.buffer)));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.preflight, decodeUpload, handle(async (caller, req, res) => {
    const { input, files } = multipartApplyInput(req);
    res.json(await preflightMarket(caller, input, files));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.apply, decodeUpload, handle(async (caller, req, res) => {
    const { input, files } = multipartApplyInput(req);
    res.json(await applyMarket(caller, input, files));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.preflightSource, handle(async (caller, req, res) => {
    const parsed = marketSourcePreflightRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
    res.set("Cache-Control", "no-store").json(await preflightMarketSource(caller, parsed.data, deps));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.applySource, handle(async (caller, req, res) => {
    const parsed = marketApplySourceRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new HttpError(400, parsed.error.message, "INVALID_REQUEST");
    res.json(await applyMarketFromSource(caller, parsed.data, deps));
  }));

  router.get(MARKET_DEPLOYMENT_ROUTES.upgradeCandidates, handle(async (caller, req, res) => {
    res.set("Cache-Control", "no-store").json(await listMarketUpgradeCandidates(caller, requireInstance(req), deps));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.uninstallPreflight, handle(async (caller, req, res) => {
    res.json(await preflightMarketUninstall(caller, requireInstance(req)));
  }));

  router.delete(MARKET_DEPLOYMENT_ROUTES.uninstall, handle(async (caller, req, res) => {
    res.json(await uninstallFromMarket(caller, requireInstance(req)));
  }));

  router.get(MARKET_DEPLOYMENT_ROUTES.adoptable, handle(async (caller, req, res) => {
    const kindParam = typeof req.query.kind === "string" ? req.query.kind : undefined;
    const kind = kindParam ? marketAdoptableKindSchema.safeParse(kindParam) : undefined;
    if (kind && !kind.success) throw new HttpError(400, "Invalid adoptable kind", "INVALID_REQUEST");
    const assets = await listAdoptableAssets(caller, kind?.data);
    res.set("Cache-Control", "no-store").json({ assets });
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.adoptPreflight, optionalUpload, handle(async (caller, req, res) => {
    const { input, files } = adoptInput(req);
    res.set("Cache-Control", "no-store").json(await preflightMarketAdopt(caller, input, files, deps));
  }));

  router.post(MARKET_DEPLOYMENT_ROUTES.adopt, optionalUpload, handle(async (caller, req, res) => {
    const { input, files } = adoptInput(req);
    res.json(await adoptMarketAsset(caller, input, files, deps));
  }));

  return router;
}
