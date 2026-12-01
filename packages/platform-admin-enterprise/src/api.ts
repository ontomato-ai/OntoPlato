import { z } from "zod";
import { platformApi, type PlatformApi, type PlatformClient } from "@ontomato/platform-admin";
import { siteTabAppearanceSchema, type SiteTabAppearance } from "./site-appearance";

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
  checkedAt: string | null;
  lastError: string | null;
  authPolicy: IdentityPluginAuthPolicy;
  directoryPolicy: IdentityPluginDirectoryPolicy;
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

/**
 * Shared platform endpoints plus enterprise domain, global account, site appearance and data governance endpoints.
 */
export type EnterprisePlatformApi = PlatformApi & ReturnType<typeof enterpriseApi>;

export function enterprisePlatformApi(client: PlatformClient): EnterprisePlatformApi {
  return { ...platformApi(client), ...enterpriseApi(client) };
}

function enterpriseApi(client: PlatformClient) {
  return {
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
    refreshIdentityPlugin: (pluginId: string): Promise<PlatformResponse<IdentityPluginAdminView>> =>
      client.post(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/refresh`),
    previewIdentityPluginDirectory: (pluginId: string): Promise<PlatformResponse<DirectorySyncReport>> =>
      client.post(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/directory/preview`),
    syncIdentityPluginDirectory: (pluginId: string): Promise<PlatformResponse<DirectorySyncReport>> =>
      client.post(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/directory/sync`),
    listIdentityPluginDirectoryRuns: (pluginId: string): Promise<PlatformResponse<IdentityPluginSyncRun[]>> =>
      client.get(`/platform/identity-plugins/${encodeURIComponent(pluginId)}/directory/runs?limit=20`),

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
