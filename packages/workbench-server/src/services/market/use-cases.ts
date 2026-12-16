import type { MarketApplyRequest, MarketOperationErrorResponse, MarketPackageInspection } from "@ontomato/contracts/market";
import { readBuildInfo } from "../../content/build-info";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { applicationMarketOwner, applicationMarketCall } from "../app-builder/market-owner";
import { readFirstPublicationOptions } from "../product-governance/authorization";
import { MarketApplyFailure, MarketInstaller } from "./installer";
import { javaMarketInstallations, readMarketAccess } from "./installation-store";
import { MARKET_PACKAGE_BYTE_LIMIT, MarketPackageError, MarketPlatformVersionError, readMarketPackage } from "./manifest";

const installer = new MarketInstaller(new Map([["application", applicationMarketOwner]]),
  javaMarketInstallations, () => readBuildInfo().version);

export interface MarketCaller {
  userId: string;
  credentials: AssistantCredentials;
}

export async function readMarketInventory(credentials: AssistantCredentials) {
  const access = await readMarketAccess(credentials);
  const firstPublicationOptions = access.scope.kind === "domain" && access.canChange
    ? await readFirstPublicationOptions(credentials)
    : null;
  return { ...access, firstPublicationOptions };
}

async function installerActor(caller: MarketCaller) {
  const { scope, canChange } = await readMarketAccess(caller.credentials);
  if (!canChange) throw new HttpError(403, "Market changes require market.change", "MANAGEMENT_FORBIDDEN");
  return { ...caller, scope };
}

function marketArchives(files: readonly Buffer[]) {
  if (files.reduce((total, file) => total + file.length, 0) > MARKET_PACKAGE_BYTE_LIMIT)
    throw new HttpError(413, "Market packages exceed the upload limit", "UPLOAD_TOO_LARGE", { maxBytes: MARKET_PACKAGE_BYTE_LIMIT });
  const keys = new Set<string>();
  return files.map(file => {
    try {
      const pack = readMarketPackage(file);
      const { id, version } = pack.manifest;
      const key = `${id}@${version}`;
      if (keys.has(key)) throw new HttpError(400, `Duplicate supplied artifact: ${key}`, "MARKET_PACKAGE_DUPLICATE");
      keys.add(key);
      return pack;
    } catch (error) {
      if (!(error instanceof MarketPackageError)) throw error;
      throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    }
  });
}

export async function inspectMarketArchives(caller: MarketCaller, files: readonly Buffer[]): Promise<MarketPackageInspection> {
  await installerActor(caller);
  const packages = marketArchives(files).map(({ manifest: { id, version, kind, title, description } }) =>
    ({ id, version, kind, title, description }));
  const [only] = packages;
  return { packages, root: packages.length === 1 ? { id: only!.id, version: only!.version } : null };
}

export async function preflightMarket(caller: MarketCaller, request: MarketApplyRequest, files: readonly Buffer[]) {
  return installer.preflight(await installerActor(caller), request, marketArchives(files));
}

export async function applyMarket(caller: MarketCaller, request: MarketApplyRequest, files: readonly Buffer[]) {
  return installer.apply(await installerActor(caller), request, marketArchives(files), "file");
}

export async function preflightMarketUninstall(caller: MarketCaller, instanceId: string) {
  return installer.preflightUninstall(await installerActor(caller), instanceId);
}

export async function uninstallFromMarket(caller: MarketCaller, instanceId: string) {
  return installer.uninstall(await installerActor(caller), instanceId);
}

export function transferMarketApplication(credentials: AssistantCredentials, appId: string) {
  return applicationMarketCall("local-maintenance", appId, credentials, {});
}

export function marketError(error: unknown): { cause: unknown; status: number; body: MarketOperationErrorResponse } {
  const cause = error instanceof MarketApplyFailure ? error.cause : error instanceof MarketPlatformVersionError
    ? new HttpError(503, error.message, "MARKET_PLATFORM_VERSION_UNAVAILABLE")
    : error;
  const status = cause instanceof HttpError ? cause.status : 500;
  const details = error instanceof MarketApplyFailure
    ? { completed: error.completed, failed: error.failed, ownerApplied: error.ownerApplied }
    : cause instanceof HttpError ? cause.details as MarketOperationErrorResponse["details"] : undefined;
  return {
    cause, status,
    body: { success: false, error: normalizeErrorBody(cause, { status, source: "workbench" }),
      ...(details !== undefined && { details }) },
  };
}
