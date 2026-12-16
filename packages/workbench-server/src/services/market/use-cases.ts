import type { MarketApplyRequest, MarketDependencyConflictDetails, MarketOperationErrorResponse, MarketPackageInspection, MarketPreflightResponse } from "@ontomato/contracts/market";
import { readBuildInfo } from "../../content/build-info";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { applicationMarketOwner, applicationMarketCall } from "../app-builder/market-owner";
import { readFirstPublicationOptions } from "../product-governance/authorization";
import { MarketApplyFailure, MarketInstaller } from "./installer";
import { javaMarketInstallations, readMarketAccess } from "./installation-store";
import { marketText } from "./text";
import { describeMarketPrepare, marketDraftRequest, selectedMarketRoot } from "./panel-forms";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { PanelFileInput } from "@ontomato/contracts/panel-upload";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { MARKET_PACKAGE_BYTE_LIMIT, MarketPackageError, MarketPlatformVersionError, readMarketPackage, type MarketKind } from "./manifest";
import type { MarketOwner } from "./owners";

const marketOwners = new Map<MarketKind, MarketOwner>([["application", applicationMarketOwner]]);
export const marketInstaller = new MarketInstaller(marketOwners, javaMarketInstallations, () => readBuildInfo().version);

export function hasMarketOwner(kind: MarketKind): boolean {
  return marketOwners.has(kind);
}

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

export const marketChangeRefusal = { reason: "Market changes require market.change" };
export const marketReadRefusal = { reason: "Market catalog requires market.read" };

export async function marketReaderAccess(credentials: AssistantCredentials) {
  const access = await readMarketAccess(credentials);
  if (!access.canRead) throw new HttpError(403, marketReadRefusal.reason, "MANAGEMENT_FORBIDDEN");
  return access;
}

export async function installerActor(caller: MarketCaller) {
  const { scope, canChange } = await readMarketAccess(caller.credentials);
  if (!canChange) throw new HttpError(403, marketChangeRefusal.reason, "MANAGEMENT_FORBIDDEN");
  return { ...caller, scope };
}

export function formatMarketPlanProblem(error: unknown, locale?: string): string {
  if (!(error instanceof HttpError) || ![400, 409, 413, 422, 502].includes(error.status)) throw error;
  let problem = error.message;
  if (error.code === "MARKET_DEPENDENCY_CONFLICT") {
    const { constraints } = error.details as MarketDependencyConflictDetails;
    problem = [problem, ...constraints.map(({ from, versionRange, scopes, uses }) =>
      marketText(locale, "dependencyConstraint", {
        artifact: `${from.id}@${from.version}`, range: versionRange,
        scopes: scopes.map(scope => marketText(locale, scope)).join(", "), uses: uses.join(", "),
      }))].join("\n");
  }
  return problem;
}

export function marketArchives(files: readonly Buffer[]) {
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

export async function prepareMarketForm(caller: MarketCaller, selection: {
  references: PanelFileInput[];
  files: PanelUploadedFile[];
}, instanceId: string | undefined, incoming: RuntimeJsonObject) {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  const packages = marketArchives(selection.files.map(file => file.bytes));
  const roots = packages.map(({ manifest: { id, version, title, description } }) => ({ id, version, title, description }));
  const selected = selectedMarketRoot(roots, incoming.root);
  let plan: MarketPreflightResponse = [];
  let problem: string | undefined;
  if (selected) {
    try {
      plan = await marketInstaller.preflight(actor, marketDraftRequest(incoming, selected, instanceId), packages);
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  const publication = !instanceId && actor.scope.kind === "domain" ? await readFirstPublicationOptions(caller.credentials) : undefined;
  return describeMarketPrepare({ references: selection.references, instanceId, incoming, selected, roots, plan, publication, problem, locale });
}

export async function preflightMarket(caller: MarketCaller, request: MarketApplyRequest, files: readonly Buffer[]) {
  return marketInstaller.preflight(await installerActor(caller), request, marketArchives(files));
}

export async function applyMarket(caller: MarketCaller, request: MarketApplyRequest, files: readonly Buffer[]) {
  return marketInstaller.apply(await installerActor(caller), request, marketArchives(files), "file");
}

export async function preflightMarketUninstall(caller: MarketCaller, instanceId: string) {
  return marketInstaller.preflightUninstall(await installerActor(caller), instanceId);
}

export async function uninstallFromMarket(caller: MarketCaller, instanceId: string) {
  return marketInstaller.uninstall(await installerActor(caller), instanceId);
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
