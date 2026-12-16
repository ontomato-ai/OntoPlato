import { Router, type NextFunction, type Request, type RequestHandler, type Response } from "express";
import multer from "multer";
import { z } from "zod";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import {
  MARKET_ROUTES, marketApplyRequestSchema,
  type MarketOperationErrorResponse,
} from "@ontomato/contracts/market";
import { readBuildInfo } from "../../content/build-info";
import { javaMarketInstallations, type MarketInstallationStore } from "../../services/market/installation-store";
import { MarketApplyFailure, MarketInstaller } from "../../services/market/installer";
import {
  MARKET_PACKAGE_BYTE_LIMIT, MarketPackageError, MarketPlatformVersionError, readMarketPackage, type MarketKind,
} from "../../services/market/manifest";
import type { MarketActor, MarketOwner } from "../../services/market/owners";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import { HttpError } from "../../utils/errors";
import { credentialsFromRequest, refuseAgentExecution, type AuthenticatedRequest } from "../../utils/request-identity";

const instanceIdSchema = z.string().uuid();
const upload = multer({
  storage: multer.memoryStorage(),
  limits: { fileSize: MARKET_PACKAGE_BYTE_LIMIT, files: 16, fields: 1 },
}).array("packages");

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
  const packages = request.files.map(file => readMarketPackage(file.buffer));
  const keys = new Set<string>();
  for (const { manifest } of packages) {
    const key = `${manifest.id}@${manifest.version}`;
    if (keys.has(key)) throw new HttpError(400, `Duplicate supplied artifact: ${key}`, "MARKET_PACKAGE_DUPLICATE");
    keys.add(key);
  }
  return { input: input.data, packages };
}

function requireInstance(req: Request) {
  const result = instanceIdSchema.safeParse(req.params.instanceId);
  if (!result.success) throw new HttpError(400, "Invalid installation instance ID", "INVALID_REQUEST");
  return result.data;
}

function handle(action: (req: Request, res: Response, next: NextFunction) => Promise<void>): RequestHandler {
  return (req, res, next) => {
    void action(req, res, next).catch(error => {
      if (error instanceof MarketPackageError) {
        next(new HttpError(400, error.message, "MARKET_PACKAGE_INVALID"));
        return;
      }
      if (error instanceof MarketPlatformVersionError) {
        next(new HttpError(503, error.message, "MARKET_PLATFORM_VERSION_UNAVAILABLE"));
        return;
      }
      const cause = error instanceof MarketApplyFailure ? error.cause : error;
      const details = error instanceof MarketApplyFailure
        ? { completed: error.completed, failed: error.failed, ownerApplied: error.ownerApplied }
        : error instanceof HttpError ? error.details as MarketOperationErrorResponse["details"] : undefined;
      if (details === undefined) {
        next(cause);
        return;
      }
      const status = cause instanceof HttpError ? cause.status : 500;
      const body: MarketOperationErrorResponse = {
        success: false, error: normalizeErrorBody(cause, { status, source: "workbench" }), details,
      };
      res.status(status).json(body);
    });
  };
}

export function createMarketRouter(
  owners: ReadonlyMap<MarketKind, MarketOwner> = new Map(),
  storage: MarketInstallationStore = javaMarketInstallations,
  platformVersion: () => string = () => readBuildInfo().version,
) {
  const router = Router();
  const installer = new MarketInstaller(owners, storage, platformVersion);
  const admit = handle(async (req, res, next) => {
    const { userId, userName, loginCode, domainName, roles } = req as AuthenticatedRequest;
    const credentials = credentialsFromRequest(req as AuthenticatedRequest);
    const scope = await storage.changeScope(credentials);
    const domainId = scope.kind === "domain" ? scope.domainId : undefined;
    const actor: MarketActor = { userId, domainId, userName, loginCode, domainName, roles, credentials, scope };
    res.locals.marketActor = actor;
    next();
  });

  router.use(rejectMarketPreview, handle(async (req, _res, next) => {
    refuseAgentExecution(req);
    next();
  }));
  router.get(MARKET_ROUTES.installations, handle(async (req, res) => {
    const inventory = await storage.list(credentialsFromRequest(req as AuthenticatedRequest));
    res.set("Cache-Control", "no-store").json(inventory);
  }));
  router.use(admit);
  router.post(MARKET_ROUTES.preflight, decodeUpload, handle(async (req, res) => {
    const { input, packages } = changeRequest(req);
    res.json(await installer.preflight(res.locals.marketActor, input, packages));
  }));
  router.post(MARKET_ROUTES.apply, decodeUpload, handle(async (req, res) => {
    const { input, packages } = changeRequest(req);
    res.json(await installer.apply(res.locals.marketActor, input, packages, "file"));
  }));
  router.post(MARKET_ROUTES.uninstallPreflight, handle(async (req, res) => {
    res.json(await installer.preflightUninstall(res.locals.marketActor, requireInstance(req)));
  }));
  router.delete(MARKET_ROUTES.uninstall, handle(async (req, res) => {
    res.json(await installer.uninstall(res.locals.marketActor, requireInstance(req)));
  }));
  return router;
}
