import { z } from "zod";
import type { AppHostCredential } from "@ontomato/contracts/app-host";
import { siteTabAppearanceSchema, type SiteTabAppearance } from "./site-appearance";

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

/** The service answered a non-2xx status; `code` is the service's error code when the body carries one. */
export class PlatformHttpError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null
  ) {
    super(message);
    this.name = "PlatformHttpError";
  }
}

/** The service's error code of a failed request (`{success:false,code,message}`), or null. */
export function platformErrorCode(error: unknown): string | null {
  if (error instanceof PlatformHttpError) return error.code;
  if (error instanceof PlatformBusinessError) {
    const code = (error.body as { code?: unknown } | null)?.code;
    return typeof code === "string" ? code : null;
  }
  return null;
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
        ...(init.body !== undefined ? { "Content-Type": "application/json" } : {}),
        "Accept-Language": context.locale(),
        "X-Requested-With": "XMLHttpRequest",
        ...credentialHeaders(credential),
        ...(init.headers as Record<string, string> | undefined),
      },
    });
    if (response.status === 401) context.onAuthFailure?.(response.status);
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new PlatformHttpError(
        body?.error || body?.message || body?.msg || `Request failed: HTTP ${response.status}`,
        response.status,
        typeof body?.code === "string" ? body.code : null
      );
    }
    return response;
  }

  async function read(path: string, init: RequestOptions, scope?: PlatformScope) {
    const json = await (await request(path, init, scope)).json();
    if (json && json.success === false) {
      throw new PlatformBusinessError(json.error || json.message || json.msg || "Request failed", json);
    }
    return json;
  }

  return {
    get: (path: string, scope?: PlatformScope) => read(path, { method: "GET" }, scope),
    post: (path: string, body?: unknown, scope?: PlatformScope) =>
      read(path, { method: "POST", body: JSON.stringify(body ?? {}) }, scope),
    put: (path: string, body: unknown, scope?: PlatformScope) =>
      read(path, { method: "PUT", body: JSON.stringify(body) }, scope),
    dispose: () => {
      disposed = true;
    },
  };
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

/** Platform administration endpoints used by the native platform pages. */
export function platformApi(client: PlatformClient) {
  return {
    getServiceInfo: () => client.get("/maintenance/getserviceinfo"),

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

    // Deployment-wide browser tab appearance.
    getSiteAppearance: async (): Promise<SiteTabAppearance> =>
      siteTabAppearanceSchema.parse((await client.get("/platform/site-appearance")).data),
    saveSiteAppearance: async (value: SiteTabAppearance): Promise<SiteTabAppearance> =>
      siteTabAppearanceSchema.parse((await client.post("/platform/site-appearance/save", value)).data),
    /** Signed jump to the external data governance platform; the ontology service signs it. */
    getDataGovernanceSsoUrl: (targetPath?: string) =>
      client.get(
        targetPath
          ? `/data-governance/sso-url?target_path=${encodeURIComponent(targetPath)}`
          : "/data-governance/sso-url"
      ),
  };
}

export type PlatformApi = ReturnType<typeof platformApi>;
