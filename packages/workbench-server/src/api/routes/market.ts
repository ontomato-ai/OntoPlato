import { Router, type NextFunction, type Request, type RequestHandler, type Response } from "express";
import multer from "multer";
import { PANEL_UPLOAD_MAX_FILES } from "@ontomato/contracts/panel-upload";
import { boundedMultipartSelection } from "../utils/bounded-multipart";
import { z } from "zod";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import {
  MARKET_ROUTES, marketApplyRequestSchema,
} from "@ontomato/contracts/market";
import {
  applyMarket, inspectMarketArchives, marketError, preflightMarket, preflightMarketUninstall,
  readMarketInventory, uninstallFromMarket, type MarketCaller,
} from "../../services/market/use-cases";
import { runPlatformUpgradePreflight } from "../../services/market/upgrade-preflight";
import { MARKET_PACKAGE_BYTE_LIMIT } from "../../services/market/manifest";
import { HttpError } from "../../utils/errors";
import { credentialsFromRequest, refuseAgentExecution, type AuthenticatedRequest } from "../../utils/request-identity";
import { createDeploymentMarketRouter } from "./market-deployment";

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

function optionalUpload(req: Request, res: Response, next: NextFunction) {
  if (req.is("multipart/form-data")) {
    decodeUpload(req, res, next);
    return;
  }
  next();
}

function upgradePreflightInput(req: Request): { input: unknown; files: Buffer[] } {
  if (req.is("multipart/form-data")) {
    if (typeof req.body?.request !== "string") {
      throw new HttpError(400, "Supply a JSON request field for platform upgrade preflight", "INVALID_REQUEST");
    }
    let json: unknown;
    try { json = JSON.parse(req.body.request); }
    catch { throw new HttpError(400, "Platform upgrade preflight request must be JSON", "INVALID_REQUEST"); }
    const files = Array.isArray(req.files) ? req.files.map(file => file.buffer) : [];
    return { input: json, files };
  }
  return { input: req.body, files: [] };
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
  router.use("/deployment", createDeploymentMarketRouter());
  router.get(MARKET_ROUTES.installations, handle(async ({ credentials }, _req, res) => {
    res.set("Cache-Control", "no-store").json(await readMarketInventory(credentials));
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
  router.post(MARKET_ROUTES.platformUpgradePreflight, optionalUpload, handle(async ({ credentials }, req, res) => {
    const { input, files } = upgradePreflightInput(req);
    res.set("Cache-Control", "no-store").json(await runPlatformUpgradePreflight(credentials, input, files));
  }));
  return router;
}
