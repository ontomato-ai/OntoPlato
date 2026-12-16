import { Router, type Express as ExpressApp, type Request, type RequestHandler, type Response } from "express";
import multer from "multer";
import { componentCatalogueQuerySchema } from "@ontomato/contracts/component-catalogue";
import {
  DOMAIN_COMPONENT_PACKAGES_PATH, DOMAIN_COMPONENT_PACKAGE_PATHS, domainPackageAssetRequestSchema,
  domainPackageInstallRequestSchema, domainPackageResolveRequestSchema,
} from "@ontomato/contracts/domain-component-packages";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import { componentCataloguePage } from "../../services/product-panels/component-catalogue";
import { deleteDomainPackage, installDomainPackage } from "../../services/component-packages/domain";
import { readDomainPackageAsset, resolveDomainPackages } from "../../services/component-packages/domain-read";
import { requireObject } from "../../services/product-governance/authorization";
import { sendAssetBytes } from "../utils/asset-bytes";
import { context, wrap } from "../utils/agent-host";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import { appsSdkBuildSchema } from "@ontomato/contracts/apps-sdk";
import {
  COMPONENT_PACKAGE_INCOMPATIBLE, componentPackageInstallRequestSchema, componentPackageParamsSchema,
  componentPackageUpgradeErrorSchema,
} from "@ontomato/contracts/component-packages";
import { credentialsFromRequest, type AuthenticatedRequest } from "../../utils/request-identity";
import { HttpError } from "../../utils/errors";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import { componentPackageAssetsPath, inspectComponentPackage } from "../../services/component-packages/release";
import {
  componentPackageArtifactDirectory, installComponentPackage, readComponentPackage, requireCompatibleComponentPackage,
  uninstallComponentPackage, type CheckComponentPackageUpgrade,
} from "../../services/component-packages/store";
import { asyncHandler } from "../utils/http";

const upload = multer({
  storage: multer.memoryStorage(),
  preservePath: true,
}).fields([{ name: "archive", maxCount: 1 }, { name: "files" }]);

const decodeUpload: RequestHandler = (req, res, next) => {
  upload(req, res, error => {
    if (error instanceof multer.MulterError) {
      next(new HttpError(400, error.message, "INVALID_REQUEST"));
      return;
    }
    next(error);
  });
};

export const requireDeploymentMaintenance: RequestHandler = (req, _res, next) => {
  const { userId, domainId } = req as AuthenticatedRequest;
  if (userId !== "superAdmin" || domainId) {
    next(new HttpError(403, "Deployment maintenance required", "FORBIDDEN"));
    return;
  }
  next();
};

function uploadParts(req: Request) {
  const { archive, files } = (req.files ?? {}) as Record<string, { originalname: string; buffer: Buffer }[]>;
  return {
    ...req.body,
    ...(archive && { archive: archive[0]!.buffer }),
    ...(files && { files: files.map(file => ({ path: file.originalname, bytes: file.buffer })) }),
  };
}

function packageActor(req: Request) {
  const { userId, userName, domainId, roles, loginCode, domainName } = req as AuthenticatedRequest;
  return { userId, userName, domainId, roles, loginCode, domainName, credentials: credentialsFromRequest(req as AuthenticatedRequest) };
}

function requireWrite(actor: ReturnType<typeof packageActor>) {
  if (actor.credentials.executionKind === "preview")
    throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
}

async function packageChange(res: Response, change: () => Promise<unknown>) {
  try {
    const result = await change();
    if (result === undefined) res.status(204).end();
    else res.json(result);
  } catch (error) {
    if (!(error instanceof HttpError) || error.status !== 409 || error.details === undefined) throw error;
    const body = { success: false, error: normalizeErrorBody(error, { status: 409, source: "workbench" }), details: error.details };
    res.status(409).json(error.code === COMPONENT_PACKAGE_INCOMPATIBLE ? componentPackageUpgradeErrorSchema.parse(body) : body);
  }
}

export const componentCatalogue = wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  res.set("Cache-Control", "no-store").json(
    await componentCataloguePage(owner, credentials, componentCatalogueQuerySchema.parse(req.query)),
  );
});

export function createDomainComponentPackagesRouter() {
  const router = Router();
  const relative = (path: string) => path.slice(DOMAIN_COMPONENT_PACKAGES_PATH.length);
  router.post(relative(DOMAIN_COMPONENT_PACKAGE_PATHS.install), decodeUpload, wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    await requireObject({ save: "COMPONENT" }, credentials);
    const parts = uploadParts(req);
    if (typeof parts.publicationAccess === "string") {
      try { parts.publicationAccess = JSON.parse(parts.publicationAccess); }
      catch { throw new HttpError(400, "Invalid publicationAccess JSON", "INVALID_REQUEST"); }
    }
    const input = domainPackageInstallRequestSchema.parse(parts);
    const actor = { ...packageActor(req), domainId: owner.domainId, diagnosticsScope: "domain" as const };
    if (input.mode === "install") requireWrite(actor);
    await packageChange(res, () => installDomainPackage(actor, input));
  }));
  router.delete("/:name", wrap(async (req, res) => {
    const { owner } = context(req);
    const { name } = componentPackageParamsSchema.parse(req.params);
    const actor = { ...packageActor(req), domainId: owner.domainId, diagnosticsScope: "domain" as const };
    requireWrite(actor);
    await packageChange(res, () => deleteDomainPackage(actor, name));
  }));
  router.post(relative(DOMAIN_COMPONENT_PACKAGE_PATHS.resolve), wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const input = domainPackageResolveRequestSchema.parse(req.body);
    res.set("Cache-Control", "no-store").json(await resolveDomainPackages(owner.domainId, credentials, input));
  }));
  router.post(relative(DOMAIN_COMPONENT_PACKAGE_PATHS.asset), wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const input = domainPackageAssetRequestSchema.parse(req.body);
    sendAssetBytes(res, await readDomainPackageAsset(owner.domainId, credentials, input));
  }));
  return router;
}

export function createComponentPackagesRouter(
  requireMaintainer: RequestHandler = requireDeploymentMaintenance,
  checkUpgrade?: CheckComponentPackageUpgrade,
) {
  const router = Router();
  router.post("/install", requireMaintainer, decodeUpload, asyncHandler(async (req, res) => {
    const input = componentPackageInstallRequestSchema.safeParse(uploadParts(req));
    if (!input.success) throw new HttpError(400, input.error.message, "INVALID_REQUEST");
    const actor = { ...packageActor(req), diagnosticsScope: "deployment" as const };
    if (input.data.mode === "install") requireWrite(actor);
    const { release, files } = await inspectComponentPackage(input.data);
    await packageChange(res, async () => {
      if (input.data.mode === "inspect") {
        await requireCompatibleComponentPackage(await readComponentPackage(release.name), release, actor, checkUpgrade);
        return release;
      }
      return installComponentPackage(release, files, actor, checkUpgrade);
    });
  }));
  router.delete("/:name", requireMaintainer, asyncHandler(async (req, res) => {
    const { name } = componentPackageParamsSchema.parse(req.params);
    const actor = { ...packageActor(req), diagnosticsScope: "deployment" as const };
    requireWrite(actor);
    await packageChange(res, () => uninstallComponentPackage(name, actor, checkUpgrade));
  }));
  router.get("/:name", asyncHandler(async (req, res) => {
    const params = componentPackageParamsSchema.safeParse(req.params);
    if (!params.success) throw new HttpError(400, "Invalid package name", "INVALID_REQUEST");
    const { name } = params.data;
    const release = await readComponentPackage(name);
    if (!release) throw new HttpError(404, `Component package '${name}' is not installed`, "COMPONENT_PACKAGE_NOT_FOUND");
    res.set("Cache-Control", "no-store").json(release);
  }));
  return router;
}

const assetParams = componentPackageParamsSchema.extend({
  digest: appsSdkBuildSchema.shape.digest,
  0: runtimeRelativePathSchema,
});

export function mountComponentPackageAssets(app: ExpressApp) {
  app.get(`${componentPackageAssetsPath}/:name/:digest/*`, asyncHandler(async (req, res, next) => {
    const params = assetParams.safeParse(req.params);
    if (!params.success) throw new HttpError(404, "Component package file not found", "NOT_FOUND");
    const { name, digest, 0: file } = params.data;
    const current = await readComponentPackage(name);
    if (current?.digest !== digest) throw new HttpError(404, "Component package release is not enabled", "NOT_FOUND");
    res.set({ "X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=0" });
    res.sendFile(file, {
      root: componentPackageArtifactDirectory(name, digest), cacheControl: false,
    }, error => {
      if (error) next(error);
    });
  }));
}
