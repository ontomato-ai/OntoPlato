import type {
  MarketArtifact,
  MarketInstallation,
  MarketInstallReceipt,
  MarketIssue,
  MarketPreflightResponse,
} from "@ontomato/contracts/market";
import { PlatformHttpError } from "../api";

export type DeploymentMarketKind =
  | "component-package"
  | "identity-plugin"
  | "data-adapter"
  | "execution-engine-adapter";

export type PluginMarketKind = "identity-plugin" | "data-adapter" | "execution-engine-adapter";
export type MarketSource = "public" | "private";
export type FileDialogMode = "install" | "upgrade";
export type GuidanceOperation = "install" | "upgrade" | "uninstall";

export interface MarketApplyFailureDetails {
  completed: readonly MarketInstallReceipt[];
  failed: MarketArtifact;
  ownerApplied: boolean;
}

export interface CatalogInstallTarget {
  source: MarketSource;
  id: string;
  version: string;
  title: string;
}

export const DEPLOYMENT_KINDS: readonly DeploymentMarketKind[] = [
  "component-package",
  "identity-plugin",
  "data-adapter",
  "execution-engine-adapter",
];

const PLUGIN_PRODUCT_KIND_ALIASES: Readonly<Record<string, PluginMarketKind>> = {
  "identity-plugin": "identity-plugin",
  IDENTITY_PLUGIN: "identity-plugin",
  "data-adapter": "data-adapter",
  DATA_ADAPTER: "data-adapter",
  DATA_ADAPTER_TYPE: "data-adapter",
  "execution-engine-adapter": "execution-engine-adapter",
  EXECUTION_ENGINE_ADAPTER: "execution-engine-adapter",
};

const KIND_LOCALE_KEYS: Readonly<Record<string, string>> = {
  "component-package": "superAdmin.market.kindComponentPackage",
  "identity-plugin": "superAdmin.market.kindIdentityPlugin",
  "data-adapter": "superAdmin.market.kindDataAdapter",
  "execution-engine-adapter": "superAdmin.market.kindExecutionEngineAdapter",
  application: "superAdmin.market.kindApplication",
  skill: "superAdmin.market.kindSkill",
};

type TranslateFn = (key: string, params?: Record<string, unknown>) => string;

export function marketErrorMessage(error: unknown, t: TranslateFn): string {
  if (error instanceof PlatformHttpError && error.serviceMessageMissing) {
    return t("admin.requestFailedWithStatus", { status: error.status });
  }
  return error instanceof Error && error.message ? error.message : t("admin.requestFailed");
}

export function kindLabel(kind: string, t: TranslateFn): string {
  const key = KIND_LOCALE_KEYS[kind];
  return key ? t(key) : kind;
}

export function sourceLabel(source: string, t: TranslateFn): string {
  return source === "private" ? t("superAdmin.market.sourcePrivate") : t("superAdmin.market.sourcePublic");
}

export function compatibleLabel(compatible: boolean | null | undefined, t: TranslateFn): string {
  if (compatible === true) return t("superAdmin.market.compatibleYes");
  if (compatible === false) return t("superAdmin.market.compatibleNo");
  return t("superAdmin.market.compatibleUnknown");
}

export function compatibleTagType(compatible: boolean | null | undefined): "success" | "danger" | "info" {
  if (compatible === true) return "success";
  if (compatible === false) return "danger";
  return "info";
}

export function installationTitle(installation: MarketInstallation): string {
  return installation.title || installation.id;
}

export function installationKind(installation: MarketInstallation): string {
  return installation.id.split(":")[1] ?? "";
}

export function isJavaPluginKind(kind: string): kind is "identity-plugin" | "data-adapter" {
  return kind === "identity-plugin" || kind === "data-adapter";
}

export function isExecutionEngineKind(kind: string): kind is "execution-engine-adapter" {
  return kind === "execution-engine-adapter";
}

export function isDiskPluginKind(kind: string): kind is PluginMarketKind {
  return isJavaPluginKind(kind) || isExecutionEngineKind(kind);
}

export function defaultRestartServiceForKind(kind: string): "agent-runtime" | "data-engine" {
  return isExecutionEngineKind(kind) ? "agent-runtime" : "data-engine";
}

export function installedPluginId(installation: MarketInstallation): string {
  const kind = installationKind(installation);
  const owned = installation.products.find(
    product => product.ownership === "installed" && PLUGIN_PRODUCT_KIND_ALIASES[product.kind] === kind,
  );
  return owned?.id ?? installation.id.split(":")[2] ?? installation.id;
}

export const installedJavaPluginId = installedPluginId;

export function pluginKeyForInstallation(installation: MarketInstallation): string | undefined {
  const kind = installationKind(installation);
  return isDiskPluginKind(kind) ? `${kind}:${installedPluginId(installation)}` : undefined;
}

export function javaPluginKeyForInstallation(installation: MarketInstallation): string | undefined {
  const kind = installationKind(installation);
  return isJavaPluginKind(kind) ? `${kind}:${installedPluginId(installation)}` : undefined;
}

export function formatProduct(product: MarketInstallation["products"][number]): string {
  const normalizedKind = PLUGIN_PRODUCT_KIND_ALIASES[product.kind] ?? product.kind;
  return `${normalizedKind}:${product.id}`;
}

export function planBlocked(steps: MarketPreflightResponse | null): boolean {
  return (steps ?? []).some(step => step.issues.length > 0);
}

export function issueReference(issue: MarketIssue): string {
  if (issue.reference) return issue.reference;
  return issue.entry ? `${issue.entry.className} (${issue.entry.primaryKey})` : "";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function artifactDetails(value: unknown): MarketArtifact | null {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.version !== "string") return null;
  return { id: value.id, version: value.version };
}

function installReceiptDetails(value: unknown): value is MarketInstallReceipt {
  return isRecord(value)
    && isRecord(value.installation)
    && typeof value.installation.instanceId === "string"
    && typeof value.installation.id === "string"
    && typeof value.installation.version === "string"
    && typeof value.restartRequired === "boolean";
}

export function applyFailureDetails(error: unknown): MarketApplyFailureDetails | null {
  if (!(error instanceof PlatformHttpError) || !isRecord(error.details)) return null;
  const failed = artifactDetails(error.details.failed);
  const completed = error.details.completed;
  if (!failed || !Array.isArray(completed) || !completed.every(installReceiptDetails) || typeof error.details.ownerApplied !== "boolean") {
    return null;
  }
  return { completed, failed, ownerApplied: error.details.ownerApplied };
}

export function uninstallRecheckDetails(error: unknown): { issues: readonly MarketIssue[]; impacts: readonly MarketIssue[] } | null {
  if (!(error instanceof PlatformHttpError) || !isRecord(error.details)) return null;
  if (!Array.isArray(error.details.issues) || error.details.issues.length === 0) return null;
  const impacts = Array.isArray(error.details.impacts) ? error.details.impacts as MarketIssue[] : [];
  return { issues: error.details.issues as MarketIssue[], impacts };
}
