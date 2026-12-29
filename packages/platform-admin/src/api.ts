import { z } from "zod";
import type { AppHostCredential } from "@ontomato/contracts/app-host";
import {
  MARKET_DEPLOYMENT_PATH,
  MARKET_DEPLOYMENT_ROUTES,
  type MarketApplyRequest,
  type MarketApplyResponse,
  type MarketApplySourceRequest,
  type MarketCatalogCoordinate,
  type MarketCatalogPlanRequestBody,
  type MarketDeploymentSourcesResponse,
  type MarketInstallation,
  type MarketKind,
  type MarketPackageInspection,
  type MarketPluginPendingStatus,
  type MarketPluginRuntimeReport,
  type MarketPreflightResponse,
  type MarketSourcePreflightRequest,
  type MarketUninstallPreflight,
  type MarketUninstallReceipt,
  type MarketUpgradeCandidatesResponse,
} from "@ontomato/contracts/market";
import { siteTabAppearanceSchema, type SiteTabAppearance } from "./site-appearance";
import type {
  AuditArchiveRow,
  AuditEventPage,
  AuditEventQuery,
  ComplianceRetentionStatus,
  QaRecordPage,
  QaRecordQuery,
} from "@ontomato/contracts/audit-trail";
import type { ModelCallStats, ModelCallStatsQuery } from "@ontomato/contracts/model-call-usage";

/**
 * Platform administration requests. The platform pages call the Java service through the gateway at `P/api/data-query/*`,
 * with the credential the host supplies. The request layer keeps no global state: one instance per page load, so a
 * credential change rebuilds the page instead of mixing two identities' data.
 */

/** The host's credential; its shape is the app host contract's, like the Manager's. */
export type PlatformCredential = AppHostCredential;

export interface PlatformRequestContext {
  /** Gateway API root without a trailing slash, e.g. `/wenshu/api`. */
  readonly apiBase: string;
  readonly credential: PlatformCredential | null;
  /** The page's current language, sent as Accept-Language. */
  readonly locale: () => string;
  /** 401 means the session expired; the host decides what to do. */
  readonly onAuthFailure?: (status: 401) => void;
}

function credentialHeaders(credential: PlatformCredential): Record<string, string> {
  switch (credential.type) {
    case "token":
      return { tk: credential.token };
    case "apiKey":
      return { "x-api-key": credential.apiKey };
    case "anonymous":
      return {};
  }
}

/** The service answered `success: false`; `body` is that response for callers that read its data. */
export class PlatformBusinessError extends Error {
  constructor(
    message: string,
    readonly body: unknown
  ) {
    super(message);
    this.name = "PlatformBusinessError";
  }
}

/** A non-2xx service answer, with owner-specific structured `details` when supplied; `serviceMessageMissing` means display layers must localize the status fallback. */
export class PlatformHttpError extends Error {
  readonly serviceMessageMissing: boolean;

  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null,
    readonly details?: unknown
  ) {
    super(message);
    this.name = "PlatformHttpError";
    this.serviceMessageMissing = message === "";
  }
}

/** The service's error code of a failed request (`{success:false,code,message}`), or null. */
export function platformErrorCode(error: unknown): string | null {
  if (error instanceof PlatformHttpError) return error.code;
  if (error instanceof PlatformBusinessError) {
    return bodyErrorCode(error.body);
  }
  return null;
}


function bodyErrorMessage(body: any, fallback: string): string {
  const nested = body?.error;
  if (typeof nested === "string" && nested) return nested;
  if (nested && typeof nested === "object") {
    const message = typeof nested.message === "string" ? nested.message : "";
    const code = typeof nested.code === "string" ? nested.code : "";
    if (code && message) return `${code}: ${message}`;
    if (message) return message;
    if (code) return code;
  }
  if (typeof body?.message === "string" && body.message) return body.message;
  if (typeof body?.msg === "string" && body.msg) return body.msg;
  return fallback;
}

function bodyErrorCode(body: any): string | null {
  if (typeof body?.code === "string") return body.code;
  const nested = body?.error;
  return nested && typeof nested === "object" && typeof nested.code === "string" ? nested.code : null;
}

function bodyErrorDetails(body: any): unknown {
  return body && typeof body === "object" && "details" in body ? body.details : undefined;
}

export type PlatformClient = ReturnType<typeof createPlatformClient>;

type RequestOptions = NonNullable<Parameters<typeof fetch>[1]>;

/**
 * Which service of the deployment an address belongs to: the data engine (Java) under `/api/data-query`, or the
 * workbench (Node) under `/api` — feedback records are the workbench's.
 */
export type PlatformScope = "/data-query" | "";

export function createPlatformClient(context: PlatformRequestContext) {
  let disposed = false;

  async function request(path: string, init: RequestOptions = {}, scope: PlatformScope = "/data-query"): Promise<Response> {
    if (disposed) throw new DOMException("Request dropped: the page was rebuilt", "AbortError");
    const credential = context.credential;
    if (!credential) throw new Error("No credential for a platform request");
    const response = await fetch(`${context.apiBase}${scope}${path}`, {
      ...init,
      headers: {
        ...(init.body !== undefined && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
        "Accept-Language": context.locale(),
        "X-Requested-With": "XMLHttpRequest",
        ...credentialHeaders(credential),
        ...(init.headers as Record<string, string> | undefined),
      },
    });
    if (response.status === 401) context.onAuthFailure?.(response.status);
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      const serviceMessage = bodyErrorMessage(body, "");
      throw new PlatformHttpError(
        serviceMessage,
        response.status,
        bodyErrorCode(body),
        bodyErrorDetails(body)
      );
    }
    return response;
  }

  async function read(path: string, init: RequestOptions, scope?: PlatformScope) {
    const json = await (await request(path, init, scope)).json();
    if (json && json.success === false) {
      throw new PlatformBusinessError(bodyErrorMessage(json, "Request failed"), json);
    }
    return json;
  }

  return {
    get: (path: string, scope?: PlatformScope) => read(path, { method: "GET" }, scope),
    post: (path: string, body?: unknown, scope?: PlatformScope) =>
      read(path, { method: "POST", body: JSON.stringify(body ?? {}) }, scope),
    postForm: (path: string, body: FormData, scope?: PlatformScope) => read(path, { method: "POST", body }, scope),
    put: (path: string, body: unknown, scope?: PlatformScope) =>
      read(path, { method: "PUT", body: JSON.stringify(body) }, scope),
    delete: (path: string, scope?: PlatformScope) => read(path, { method: "DELETE" }, scope),
    download: (path: string, body?: unknown, scope?: PlatformScope) =>
      request(path, { method: "POST", body: JSON.stringify(body ?? {}) }, scope),
    /** A GET whose response is a file rather than the JSON envelope. */
    getFile: (path: string, scope?: PlatformScope) => request(path, { method: "GET" }, scope),
    dispose: () => {
      disposed = true;
    },
  };
}

/** Deployment market catalogue summary returned by the workbench; it is direct JSON, not the Java `{success,data}` envelope. */
export interface MarketDeploymentCatalogItem {
  source: "public" | "private";
  id: string;
  kind: MarketKind;
  maintainer: { name: string; contact?: string };
  version: string;
  title: string;
  description: string;
  platformRange: string;
  provides: string[];
  archived: boolean;
  hasArchivedVersions: boolean;
  versionCount: number;
  compatible: boolean | null;
  installSupported: boolean;
  installUnavailableReason?: string;
  installedCount: number;
  installedVersion?: string;
}

export interface MarketDeploymentCatalogResponse {
  canChange: boolean;
  items: MarketDeploymentCatalogItem[];
  diagnostics: string[];
}

export interface MarketDeploymentCatalogRelease {
  version: string;
  platformRange: string;
  title: string;
  description: string;
  provides: string[];
  inputs: unknown[];
  archived: boolean;
  recommended?: boolean;
  compatible?: boolean | null;
}

export interface MarketDeploymentCatalogEntryResponse {
  canChange: boolean;
  scope: { kind: "deployment" } | { kind: "domain"; domainId: string };
  source: "public" | "private";
  entry: {
    id: string;
    kind: MarketKind;
    maintainer: { name: string; contact?: string };
  };
  release: MarketDeploymentCatalogRelease;
  hasArchivedVersions: boolean;
  versionCount: number;
  hasOtherVersions: boolean;
  compatible: boolean | null;
  installSupported: boolean;
  installUnavailableReason?: string;
  installedCount: number;
  installedVersion?: string;
}

export interface MarketDeploymentCatalogVersionsResponse {
  source: "public" | "private";
  entry: { id: string; kind: MarketKind; maintainer: { name: string; contact?: string } };
  installSupported: boolean;
  versions: MarketDeploymentCatalogRelease[];
}

export interface MarketDeploymentCatalogPlanResult {
  root: MarketCatalogCoordinate;
  platformVersion: string;
  scope: "deployment" | "domain";
  steps: Array<{
    source: "public" | "private";
    id: string;
    kind: MarketKind;
    version: string;
    title: string;
    description: string;
    platformRange: string;
    scope: "deployment" | "domain";
    crossScope: boolean;
    installSupported: boolean;
    installUnavailableReason?: string;
    requires: unknown[];
    siteInputs: unknown[];
  }>;
  tooManyFiles: boolean;
  maxFiles: number;
  maxBytes: number;
  crossScopeSteps: Array<{ id: string; version: string; scope: "deployment" | "domain" }>;
}

export interface MarketDeploymentSourcePreflightResponse {
  source: "public" | "private";
  artifact: { id: string; version: string };
  coordinates: MarketCatalogCoordinate[];
  plan: MarketPreflightResponse;
}

export interface MarketDeploymentInstallationsResponse {
  canRead: boolean;
  canChange: boolean;
  scope: { kind: "deployment" } | { kind: "domain"; domainId: string };
  installations: MarketInstallation[] | null;
  pluginRuntime?: MarketPluginRuntimeReport;
  firstPublicationOptions: null | {
    title: string;
    intro: string;
    bullets: string[];
    buttonLabel: string;
    operationLabel: string;
  };
}

export interface MarketDeploymentDownload {
  blob: Blob;
  filename: string;
}

/** A domain account as the account searches return it. */
export interface AccountSummary {
  id: string;
  loginCode: string;
  userName: string;
}

/** A row of the super admin account list: an ordinary account and the domains it belongs to. */
export interface GlobalAccount {
  id: string;
  loginCode: string;
  userName: string;
  domains: { id: string; name: string }[];
}

export interface IdentityPluginAuthPolicy {
  autoProvision: boolean;
  provisionDomainIds: string[];
  provisionRoleNames: string[];
  allowedDomains: string[];
}

export interface IdentityPluginDirectoryPolicy {
  cron: string;
  targetDomainIds: string[];
  allowGlobalAccountDelete: boolean;
  allowDomainMembershipRevoke: boolean;
}

export interface IdentityPluginSyncRun {
  runId: string;
  pluginId: string;
  mode: string;
  triggerSource: string;
  triggeredBy: string;
  snapshotId: string;
  status: string;
  startedAtEpochMs: number;
  finishedAtEpochMs: number;
  summaryJson: string;
  errorCode: string | null;
  errorMessage: string | null;
}

export interface IdentityPluginAdminView {
  id: string;
  enabled: boolean;
  order: number;
  status: string;
  allowedCapabilities: string[];
  effectiveCapabilities: string[];
  pluginVersion: string | null;
  displayName: Record<string, string>;
  pluginDir: string;
  jarName: string | null;
  declaredApiVersion: string | null;
  expectedApiVersion: number;
  lastError: string | null;
  authPolicy: IdentityPluginAuthPolicy | null;
  directoryPolicy: IdentityPluginDirectoryPolicy | null;
  latestRun: IdentityPluginSyncRun | null;
  artifactVersion?: string | null;
  artifactChecksum?: string | null;
  pendingStatus?: MarketPluginPendingStatus | null;
}

export interface IdentityPluginSyncSkippedItem {
  who: string;
  domainId: string | null;
  reason: string;
}

export interface IdentityPluginDomainSyncReport {
  domainId: string;
  status: string;
  organizationsCreated: number;
  organizationsDeleted: number;
  accountsCreated: number;
  accountsJoined: number;
  membershipsChanged: number;
  attributesChanged: number;
  domainMembershipsRevoked: number;
  orgsWithoutRoleGrants: string[][];
  warnings: string[];
  skipped: IdentityPluginSyncSkippedItem[];
  error: string | null;
}

export interface DirectorySyncReport {
  runId: string;
  pluginId: string;
  mode: "PREVIEW" | "SYNC" | string;
  status: "SUCCESS" | "PARTIAL" | "FAILED" | string;
  snapshotId: string;
  startedAt: string;
  finishedAt: string;
  domains: IdentityPluginDomainSyncReport[];
  globalAccountsDeleted: number;
  warnings: string[];
  skipped: IdentityPluginSyncSkippedItem[];
  errorCode: string | null;
  errorMessage: string | null;
}

export interface PlatformResponse<T> {
  success?: boolean;
  data: T;
}

const healthBuildSchema = z.object({
  build: z
    .object({
      version: z.string(),
      sources: z.array(z.object({ id: z.string(), revision: z.string() })).optional(),
    })
    .optional(),
});

export type PlatformHealthInfo = z.infer<typeof healthBuildSchema>;

/** One of the signed-in member's own API keys in the current domain; the plaintext is never read back. */
const ownApiKeySchema = z.object({
  id: z.string().min(1),
  name: z.string(),
  createdAt: z.number(),
  lastUsedAt: z.number().nullable(),
});

export type OwnApiKey = z.infer<typeof ownApiKeySchema>;

/** A key just created: the only response that carries its plaintext. */
const createdApiKeySchema = ownApiKeySchema.extend({ apiKey: z.string().min(1) });

export type CreatedApiKey = z.infer<typeof createdApiKeySchema>;

export function buildDomainSaveRequest(form: {
  editingId: string;
  name: string;
  description: string;
  adminLoginCode: string;
  adminPassword?: string;
}): { path: string; body: Record<string, string> } {
  const naming = { domainName: form.name, domainDesc: form.description };
  return form.editingId
    ? { path: "/domain/update", body: { domainId: form.editingId, ...naming } }
    : {
        path: "/domain/create",
        body: {
          adminLoginCode: form.adminLoginCode,
          adminPassword: form.adminPassword ?? "",
          ...naming,
        },
      };
}

const deploymentMarketBase = MARKET_DEPLOYMENT_PATH.replace(/^\/api/u, "");

function deploymentMarketRoute(route: string): string {
  return `${deploymentMarketBase}${route}`;
}

function fillDeploymentMarketRoute(route: string, values: Record<string, string>): string {
  return Object.entries(values).reduce(
    (path, [key, value]) => path.replace(`:${key}`, encodeURIComponent(value)),
    route,
  );
}

function deploymentMarketMultipart(request: unknown, files: readonly File[]): FormData {
  const form = new FormData();
  form.set("request", JSON.stringify(request));
  for (const file of files) form.append("packages", file, file.name);
  return form;
}

function deploymentMarketFileUpload(files: readonly File[]): FormData {
  const form = new FormData();
  for (const file of files) form.append("packages", file, file.name);
  return form;
}

function attachmentFilename(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const encoded = /filename\*=UTF-8''([^;]+)/iu.exec(header)?.[1];
  if (encoded) {
    try {
      return decodeURIComponent(encoded);
    } catch {
      // Fall through to the ASCII filename when a proxy malformed the encoded one.
    }
  }
  return /filename="?([^";]+)"?/iu.exec(header)?.[1] ?? fallback;
}

function queryString(query: Record<string, unknown>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

/** Platform administration endpoints used by the native platform pages. */
export function platformApi(client: PlatformClient) {
  return {
    getServiceInfo: () => client.get("/maintenance/getserviceinfo"),
    getModelCallStats: (query: ModelCallStatsQuery = {}): Promise<ModelCallStats> =>
      client.get(`/audit-trail/model-calls${queryString(query)}`, ""),
    listAuditEvents: (query: AuditEventQuery): Promise<AuditEventPage> =>
      client.get(`/audit-trail/events${queryString(query)}`, ""),
    exportAuditEvents: async (filters: Omit<AuditEventQuery, "limit" | "offset">) => {
      const response = await client.download("/audit-trail/export", filters, "");
      return {
        blob: await response.blob(),
        filename: attachmentFilename(response.headers.get("content-disposition"), "audit-events.csv"),
      };
    },
    listAuditArchives: (): Promise<{ items: AuditArchiveRow[] }> =>
      client.get("/audit-trail/archives", ""),
    downloadAuditArchive: async (id: string) => {
      const response = await client.getFile(`/audit-trail/archives/${encodeURIComponent(id)}/download`, "");
      return {
        blob: await response.blob(),
        filename: attachmentFilename(response.headers.get("content-disposition"), `${id}.jsonl.gz`),
      };
    },
    getComplianceRetention: (): Promise<ComplianceRetentionStatus> =>
      client.get("/audit-trail/retention", ""),
    listQaRecords: (query: QaRecordQuery): Promise<QaRecordPage> =>
      client.get(`/audit-trail/qa-records${queryString(query)}`, ""),

    // Super admin console: domains with their built-in domain administrators, and the global account list.
    listDomainsWithAdmins: () => client.post("/domain/listWithAdmins"),
    saveDomain: (form: Parameters<typeof buildDomainSaveRequest>[0]) => {
      const { path, body } = buildDomainSaveRequest(form);
      return client.post(path, body);
    },
    deleteDomain: (domainId: string) => client.post("/domain/delete", { domainId }),
    searchGlobalAccounts: (keyword: string, pageNum: number, pageSize: number) =>
      client.post("/user/searchGlobalAccounts", { keyword, pageNum, pageSize }),
    deleteGlobalAccount: (userId: string) => client.post("/user/deleteGlobalByIds", [userId]),
    getLoginPublicKey: () => client.get("/sso/publicKey"),
    resetUserPassword: (payload: unknown) => client.post("/user/resetUserPasswdByAdmin", payload),

    // Super admin identity plugin operations. These views never carry plugin secrets.
    listIdentityPlugins: (): Promise<PlatformResponse<IdentityPluginAdminView[]>> =>
      client.get("/platform/identity-plugins"),
    previewIdentityPluginDirectory: (pluginId: string): Promise<PlatformResponse<DirectorySyncReport>> =>
      client.post(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/directory/preview`),
    syncIdentityPluginDirectory: (pluginId: string): Promise<PlatformResponse<DirectorySyncReport>> =>
      client.post(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/directory/sync`),
    listIdentityPluginDirectoryRuns: (pluginId: string): Promise<PlatformResponse<IdentityPluginSyncRun[]>> =>
      client.get(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/directory/runs?limit=20`),

    // The signed-in member's own API keys in the current domain.
    listOwnApiKeys: async (): Promise<OwnApiKey[]> =>
      z.array(ownApiKeySchema).parse((await client.get("/user/apiKeys")).data),
    createOwnApiKey: async (name: string): Promise<CreatedApiKey> =>
      createdApiKeySchema.parse((await client.post("/user/apiKeys/create", { name })).data),
    deleteOwnApiKey: (id: string) => client.post("/user/apiKeys/delete", { id }),

    // Deployment health and build identity from the workbench server (`/api/health`).
    getHealth: async (): Promise<PlatformHealthInfo> =>
      healthBuildSchema.parse(await client.get("/health", "")),

    // Deployment-level plugin and component package market, served by the workbench under `/api/market/deployment`.
    getMarketDeploymentSources: (): Promise<MarketDeploymentSourcesResponse> =>
      client.get(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.sources), ""),
    getMarketDeploymentCatalog: (params: {
      source?: "all" | "public" | "private";
      kind?: "all" | MarketKind;
      search?: string;
    } = {}): Promise<MarketDeploymentCatalogResponse> => {
      const query = new URLSearchParams();
      if (params.source && params.source !== "all") query.set("source", params.source);
      if (params.kind && params.kind !== "all") query.set("kind", params.kind);
      if (params.search?.trim()) query.set("search", params.search.trim());
      const suffix = query.toString() ? `?${query.toString()}` : "";
      return client.get(`${deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.catalog)}${suffix}`, "");
    },
    getMarketDeploymentCatalogEntry: (
      source: "public" | "private",
      id: string,
      version?: string,
    ): Promise<MarketDeploymentCatalogEntryResponse> => {
      const route = fillDeploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.catalogEntry, { source, id });
      const suffix = version ? `?version=${encodeURIComponent(version)}` : "";
      return client.get(`${deploymentMarketRoute(route)}${suffix}`, "");
    },
    getMarketDeploymentCatalogVersions: (
      source: "public" | "private",
      id: string,
    ): Promise<MarketDeploymentCatalogVersionsResponse> =>
      client.get(deploymentMarketRoute(fillDeploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.catalogVersions, { source, id })), ""),
    planMarketDeploymentCatalog: (input: Omit<MarketCatalogPlanRequestBody, "scope">): Promise<MarketDeploymentCatalogPlanResult> =>
      client.post(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.catalogPlan), input, ""),
    downloadMarketDeploymentBundle: async (input: Omit<MarketCatalogPlanRequestBody, "scope">): Promise<MarketDeploymentDownload> => {
      const response = await client.download(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.downloadBundle), input, "");
      return {
        blob: await response.blob(),
        filename: attachmentFilename(response.headers.get("content-disposition"), "ontoplato-market-bundle.zip"),
      };
    },
    getMarketDeploymentInstallations: (): Promise<MarketDeploymentInstallationsResponse> =>
      client.get(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.installations), ""),
    inspectMarketDeploymentPackages: (files: readonly File[]): Promise<MarketPackageInspection> =>
      client.postForm(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.inspect), deploymentMarketFileUpload(files), ""),
    preflightMarketDeploymentFiles: (
      input: MarketApplyRequest,
      files: readonly File[],
    ): Promise<MarketPreflightResponse> =>
      client.postForm(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.preflight), deploymentMarketMultipart(input, files), ""),
    applyMarketDeploymentFiles: (
      input: MarketApplyRequest,
      files: readonly File[],
    ): Promise<MarketApplyResponse> =>
      client.postForm(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.apply), deploymentMarketMultipart(input, files), ""),
    preflightMarketDeploymentSource: (input: MarketSourcePreflightRequest): Promise<MarketDeploymentSourcePreflightResponse> =>
      client.post(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.preflightSource), input, ""),
    applyMarketDeploymentSource: (input: MarketApplySourceRequest): Promise<MarketApplyResponse> =>
      client.post(deploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.applySource), input, ""),
    getMarketDeploymentUpgradeCandidates: (instanceId: string): Promise<MarketUpgradeCandidatesResponse> =>
      client.get(deploymentMarketRoute(fillDeploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.upgradeCandidates, { instanceId })), ""),
    preflightMarketDeploymentUninstall: (instanceId: string): Promise<MarketUninstallPreflight> =>
      client.post(deploymentMarketRoute(fillDeploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.uninstallPreflight, { instanceId })), {}, ""),
    uninstallMarketDeploymentInstallation: (instanceId: string): Promise<MarketUninstallReceipt> =>
      client.delete(deploymentMarketRoute(fillDeploymentMarketRoute(MARKET_DEPLOYMENT_ROUTES.uninstall, { instanceId })), ""),

    // Deployment-wide browser tab appearance.
    getSiteAppearance: async (): Promise<SiteTabAppearance> =>
      siteTabAppearanceSchema.parse((await client.get("/platform/site-appearance")).data),
    saveSiteAppearance: async (value: SiteTabAppearance): Promise<SiteTabAppearance> =>
      siteTabAppearanceSchema.parse((await client.post("/platform/site-appearance/save", value)).data),
  };
}

export type PlatformApi = ReturnType<typeof platformApi>;
