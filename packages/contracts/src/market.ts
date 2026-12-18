import semver from "semver";
import { z } from "zod";
import type { PlatformErrorBody } from "./error-body";
import { firstPublicationAccessSchema, firstPublicationOptionsSchema } from "./object-publication";

export const MARKET = "platform:Market";
export const MARKET_MANIFEST_NAME = "ontoplato-market.json";
export const MARKET_PACKAGE_BYTE_LIMIT = 512 * 1024 * 1024;
export const MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT = 768 * 1024 * 1024;
export const MARKET_OPERATIONS = {
  apply: "market.apply",
  applySource: "market.applySource",
  downloadBundle: "market.downloadBundle",
  uninstall: "market.uninstall",
  exportApplication: "market.exportApplication",
  localMaintenance: "market.localMaintenance",
} as const;

export const MARKET_PATH = "/api/market";
export const MARKET_ROUTES = {
  installations: "/installations",
  inspect: "/inspect",
  preflight: "/preflight",
  apply: "/apply",
  uninstallPreflight: "/installations/:instanceId/uninstall-preflight",
  uninstall: "/installations/:instanceId",
  exportApplication: "/applications/:appId/export",
  previewApplicationExport: "/applications/:appId/export-preview",
  transferApplication: "/applications/:appId/local-maintenance",
  platformUpgradePreflight: "/platform-upgrade-preflight",
} as const;

export const MARKET_DEPLOYMENT_PATH = "/api/market/deployment";
export const MARKET_DEPLOYMENT_ROUTES = {
  sources: "/sources",
  catalog: "/catalog",
  catalogEntry: "/catalog/:source/:id",
  catalogVersions: "/catalog/:source/:id/versions",
  catalogPlan: "/catalog/plan",
  downloadBundle: "/catalog/bundle",
  installations: "/installations",
  inspect: "/inspect",
  preflight: "/preflight",
  apply: "/apply",
  preflightSource: "/source/preflight",
  applySource: "/source/apply",
  upgradeCandidates: "/installations/:instanceId/upgrade-candidates",
  uninstallPreflight: "/installations/:instanceId/uninstall-preflight",
  uninstall: "/installations/:instanceId",
} as const;

const name = z.string().min(1);
export const marketKindSchema = z.enum([
  "component-package", "application", "identity-plugin", "data-adapter", "execution-engine-adapter", "skill",
]);
export type MarketKind = z.infer<typeof marketKindSchema>;
const slug = "[a-z0-9]+(?:[-_.][a-z0-9]+)*";
export const marketIdSchema = z.string().regex(
  new RegExp(`^${slug}:(${marketKindSchema.options.join("|")}):${slug}$`, "u"),
  "Expected a market identifier in publisher:kind:name format",
);
export const marketScopeKindSchema = z.enum(["deployment", "domain"]);
export type MarketScopeKind = z.infer<typeof marketScopeKindSchema>;
export const MARKET_KIND_SCOPES: Readonly<Record<MarketKind, readonly [MarketScopeKind, ...MarketScopeKind[]]>> = {
  application: ["domain"],
  skill: ["domain"],
  "component-package": ["domain", "deployment"],
  "identity-plugin": ["deployment"],
  "data-adapter": ["deployment"],
  "execution-engine-adapter": ["deployment"],
};
export function marketKindSupportsScope(kind: MarketKind, scope: MarketScopeKind): boolean {
  return MARKET_KIND_SCOPES[kind].includes(scope);
}
export const marketScopeSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("deployment") }).strict(),
  z.object({ kind: z.literal("domain"), domainId: name }).strict(),
]);
export const marketSourceLevelSchema = z.enum(["public", "private"]);
export const marketAcquisitionSchema = z.enum(["file", "source"]);
export const marketSourceStatusSchema = z.enum(["loading", "available", "empty", "unavailable"]);
export const marketSourceReasonCodeSchema = z.enum([
  "timeout", "auth_rejected", "network_error", "http_error", "invalid_format", "invalid_config",
]);

export const marketCatalogCoordinateSchema = z.object({
  source: marketSourceLevelSchema,
  id: marketIdSchema,
  version: name,
}).strict();

export const marketSourceStateSchema = z.object({
  source: marketSourceLevelSchema,
  configured: z.boolean(),
  status: marketSourceStatusSchema,
  entryCount: z.number().int().nonnegative(),
  reasonCode: marketSourceReasonCodeSchema.optional(),
  reason: name.optional(),
}).strict();

export const marketCatalogPlanRequestSchema = z.object({
  source: marketSourceLevelSchema,
  id: marketIdSchema,
  version: name,
  platformVersion: name,
  scope: marketScopeKindSchema,
}).strict();

const trimmedText = z.string().min(1).refine(value => value.trim() === value && value.length > 0);

/** Return true iff `value` is a canonical SemVer version (`major.minor.patch[-pre][+build]`). */
export function isCanonicalMarketSemver(value: string): boolean {
  const parsed = semver.parse(value);
  return parsed !== null && value === parsed.version + (parsed.build.length ? `+${parsed.build.join(".")}` : "");
}

/** Return true iff `value` is a non-empty trimmed valid SemVer range. */
export function isValidMarketSemverRange(value: string): boolean {
  return value.trim() === value && value.length > 0 && semver.validRange(value) !== null;
}

export const marketSemverSchema = z.string().refine(
  isCanonicalMarketSemver,
  "Expected a canonical SemVer version",
);
export const marketSemverRangeSchema = trimmedText.refine(
  isValidMarketSemverRange,
  "Expected a SemVer range",
);
export const marketBuiltinDeclarationSchema = z.object({
  id: marketIdSchema,
  handoff: trimmedText,
}).strict();
export const marketApplicationBuiltinSchema = marketBuiltinDeclarationSchema.refine(
  value => value.id.split(":")[1] === "application",
  { path: ["id"], message: "Application builtin market identifier must have kind 'application'" },
);
export const marketBuiltinEntrySchema = z.object({
  id: marketIdSchema,
  kind: marketKindSchema,
  builtinId: name,
  handoff: trimmedText,
}).strict().refine(
  value => value.id.split(":")[1] === value.kind,
  { path: ["kind"], message: "Builtin kind must match its market identifier" },
);
export const marketArchitectureSchema = z.enum(["amd64", "arm64"]);
export const marketPluginRestartServiceSchema = z.enum(["data-engine", "agent-runtime"]);
export const marketTargetPluginSpiSchema = z.object({
  identityApiVersion: z.number().int().positive().optional(),
  adapterApiVersion: z.number().int().positive().optional(),
  executionEngineApiVersion: z.number().int().positive().optional(),
}).strict();

export const marketBuiltinsFileSchema = z.object({
  builtins: z.array(marketBuiltinEntrySchema),
  targetPluginSpi: marketTargetPluginSpiSchema.optional(),
  builtinExecutionEngines: z.array(name).optional(),
}).strict();

const FLOATING_RELEASE_CHANNELS = new Set(["dev", "rc", "latest", "develop", "main"]);
const CANONICAL_SEMVER_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$/u;
const GIT_COMMIT_RE = /^[a-f0-9]{7,40}$/u;
const IMAGE_DIGEST_RE = /^(?:(?:[a-zA-Z0-9.-]+(?::\d+)?(?:\/[a-zA-Z0-9._-]+)+|[a-zA-Z0-9._-]+)(?::[a-zA-Z0-9._-]+)?@)?sha256:[a-f0-9]{64}$/u;
const RELEASE_TAG_RE = /^v?(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:@([a-f0-9]{7,40}))?$/u;
const FLOATING_PRERELEASE_RE = /^(?:dev|rc|latest)$/iu;

export function isExactMarketTargetRelease(value: string): boolean {
  if (!value || value.trim() !== value || /\s/u.test(value)) return false;
  if (FLOATING_RELEASE_CHANNELS.has(value.toLowerCase())) return false;
  if (IMAGE_DIGEST_RE.test(value) || GIT_COMMIT_RE.test(value)) return true;
  const tag = RELEASE_TAG_RE.exec(value);
  if (!tag) return false;
  const [, prerelease, commit] = tag;
  if (prerelease && !commit && FLOATING_PRERELEASE_RE.test(prerelease)) return false;
  return true;
}

export const marketTargetReleaseSchema = trimmedText.refine(
  isExactMarketTargetRelease,
  "Target release must identify an exact release tag, commit SHA, or image digest (bare dev, rc, and latest are rejected)",
);

export const marketTargetVersionSchema = trimmedText.refine(
  value => !FLOATING_RELEASE_CHANNELS.has(value.toLowerCase()) && CANONICAL_SEMVER_RE.test(value),
  "Target version must be an exact SemVer version (bare dev, rc, and latest are rejected)",
);

export const marketPlatformUpgradePreflightRequestSchema = z.object({
  targetRelease: marketTargetReleaseSchema,
  targetVersion: marketTargetVersionSchema,
  targetBuiltins: marketBuiltinsFileSchema,
  targetPluginSpi: marketTargetPluginSpiSchema.optional(),
  targetArchitecture: marketArchitectureSchema.optional(),
}).strict().superRefine(({ targetBuiltins }, context) => {
  const seen = new Set<string>();
  targetBuiltins.builtins.forEach((entry, index) => {
    if (seen.has(entry.id)) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["targetBuiltins", "builtins", index, "id"],
        message: `Duplicate built-in market identifier: ${entry.id}`,
      });
    }
    seen.add(entry.id);
  });
});

export const marketUpgradeVerdictSchema = z.enum([
  "compatible",
  "platform_incompatible",
  "dependency_mismatch",
  "input_mapping_required",
  "candidate_unconfirmed",
  "builtin_absorbed",
]);

export const marketUpgradeUnconfirmedFactSchema = z.enum([
  "original_declaration",
  "range_only_candidate",
  "target_sdk",
  "owner_sdk",
  "owner_spi",
  "owner_engine",
  "runtime_facts",
  "source_unavailable",
]);

export const marketUpgradeCandidateSchema = z.object({
  source: z.union([marketSourceLevelSchema, z.literal("file")]),
  id: marketIdSchema,
  version: name,
  platformRange: name,
  matchLevel: z.enum(["range_only", "artifact_checked"]),
  ownerConfirmed: z.boolean(),
  unconfirmedFacts: z.array(marketUpgradeUnconfirmedFactSchema),
  unmappedInputs: z.array(name),
  dependencyIssues: z.array(name),
  requiredDependencies: z.array(marketCatalogCoordinateSchema),
}).strict();

export const marketUpgradeBuiltinHandoffSchema = z.object({
  builtinId: name,
  guidance: trimmedText,
  checklist: z.array(name).min(1),
}).strict();

export const marketUpgradePreflightRowSchema = z.object({
  scope: marketScopeSchema,
  instanceId: z.string().uuid(),
  id: marketIdSchema,
  kind: marketKindSchema,
  title: name,
  installedVersion: name,
  platformRange: name,
  targetVersion: name,
  verdict: marketUpgradeVerdictSchema,
  reason: name,
  candidates: z.array(marketUpgradeCandidateSchema),
  unconfirmedFacts: z.array(marketUpgradeUnconfirmedFactSchema),
  unmappedInputs: z.array(name).optional(),
  handoff: marketUpgradeBuiltinHandoffSchema.optional(),
}).strict();

export const marketPlatformUpgradePreflightResponseSchema = z.object({
  currentVersion: name,
  targetRelease: name,
  targetVersion: name,
  callerScope: marketScopeSchema,
  sources: z.array(marketSourceStateSchema),
  rows: z.array(marketUpgradePreflightRowSchema),
}).strict();

export function encodeMarketCatalogRef(source: z.infer<typeof marketSourceLevelSchema>, id: string): string {
  return `${source}/${id}`;
}

export function parseMarketCatalogRef(ref: string): { source: z.infer<typeof marketSourceLevelSchema>; id: string } | null {
  const slash = ref.indexOf("/");
  if (slash <= 0) return null;
  const source = marketSourceLevelSchema.safeParse(ref.slice(0, slash));
  const id = marketIdSchema.safeParse(ref.slice(slash + 1));
  if (!source.success || !id.success) return null;
  return { source: source.data, id: id.data };
}

export const marketArtifactSchema = z.object({ id: name, version: name }).strict();
export const marketInputTargetSchema = z.object({
  id: name,
  scope: marketScopeSchema,
  installationId: z.string().uuid().optional(),
}).strict();
const marketChoicesSchema = z.object({
  inputs: z.record(z.string(), marketInputTargetSchema.nullable()).optional(),
  publicationAccess: firstPublicationAccessSchema.optional(),
}).strict();
const operation = z.object({
  artifact: marketArtifactSchema,
  choices: z.record(z.string(), marketChoicesSchema).optional(),
});
export const marketApplyRequestSchema = z.discriminatedUnion("operation", [
  operation.extend({ operation: z.literal("install") }).strict(),
  operation.extend({ operation: z.literal("upgrade"), instanceId: z.string().uuid() }).strict(),
]);

export const marketApplySourceRequestSchema = z.discriminatedUnion("operation", [
  operation.extend({
    operation: z.literal("install"),
    source: marketSourceLevelSchema,
    coordinates: z.array(marketCatalogCoordinateSchema).min(1),
  }).strict(),
  operation.extend({
    operation: z.literal("upgrade"),
    instanceId: z.string().uuid(),
    source: marketSourceLevelSchema,
    coordinates: z.array(marketCatalogCoordinateSchema).min(1),
  }).strict(),
]);

export const marketSourcePreflightRequestSchema = z.discriminatedUnion("operation", [
  z.object({
    operation: z.literal("install"),
    source: marketSourceLevelSchema,
    id: marketIdSchema,
    version: name,
    choices: z.record(z.string(), marketChoicesSchema).optional(),
  }).strict(),
  z.object({
    operation: z.literal("upgrade"),
    instanceId: z.string().uuid(),
    source: marketSourceLevelSchema,
    id: marketIdSchema,
    version: name,
    choices: z.record(z.string(), marketChoicesSchema).optional(),
  }).strict(),
]);

export const marketPluginRuntimeStatusSchema = z.enum([
  "loaded",
  "unconfigured",
  "not_found",
  "failed",
  "unavailable",
]);

export const marketPluginPendingStatusSchema = z.enum([
  "active",
  "pending_enable",
  "pending_replace",
  "pending_remove",
]);

export const marketPluginRuntimeFactSchema = z.object({
  kind: z.enum(["identity-plugin", "data-adapter", "execution-engine-adapter"]),
  pluginId: name,
  displayName: name.optional(),
  instanceId: z.string().uuid().optional(),
  marketId: marketIdSchema.optional(),
  runtimeStatus: marketPluginRuntimeStatusSchema,
  nativeStatus: name.optional(),
  loadedMarketId: marketIdSchema.optional(),
  loadedVersion: name.optional(),
  loadedChecksum: name.optional(),
  jarName: name.optional(),
  declaredApiVersion: name.optional(),
  expectedApiVersion: z.number().int().positive().optional(),
  failureReason: name.optional(),
  capabilities: z.array(name).optional(),
  adapterTypes: z.array(name).optional(),
  pendingStatus: marketPluginPendingStatusSchema.nullable(),
  diskPresent: z.boolean().optional(),
  diskMarketId: marketIdSchema.optional(),
  diskVersion: name.optional(),
  diskChecksum: name.optional(),
  diskDeclaredApiVersion: name.optional(),
  diskDeclaredApiVersions: z.array(name).optional(),
  diskMissingApiVersionHeader: z.boolean().optional(),
  diskArchitectures: z.array(marketArchitectureSchema).optional(),
  diskProblem: name.optional(),
  restartRequired: z.boolean(),
  restartService: marketPluginRestartServiceSchema.optional(),
  architectures: z.array(marketArchitectureSchema).optional(),
  runtimeArchitecture: marketArchitectureSchema.optional(),
}).strict();

export const marketPluginRuntimeReportSchema = z.object({
  readable: z.boolean(),
  error: name.optional(),
  executionEngineReadable: z.boolean().optional(),
  executionEngineError: name.optional(),
  runtimeArchitecture: marketArchitectureSchema.optional(),
  plugins: z.array(marketPluginRuntimeFactSchema),
}).strict();

export const marketPostInstallTargetSchema = z.object({
  className: name,
  primaryKey: name,
  label: name,
  editable: z.boolean().optional(),
}).strict();

export const marketPostInstallGuidanceSchema = z.object({
  message: name,
  settingsPath: name,
  targets: z.array(marketPostInstallTargetSchema),
  restartService: name.optional(),
  restartHint: name.optional(),
  configFile: name.optional(),
  configSnippet: name.optional(),
  envVars: z.array(name).optional(),
  steps: z.array(name).optional(),
  verifyPath: name.optional(),
}).strict();

const marketProductSchema = z.object({
  kind: name,
  id: name,
  version: name,
  ownership: z.enum(["installed", "reused"]),
  sourceId: name.optional(),
}).strict();
const marketGrantSchema = z.object({ policyId: name, targetKind: name, targetId: name, verb: name }).strict();
export const marketFactsSchema = z.object({
  products: z.array(marketProductSchema).min(1),
  grants: z.array(marketGrantSchema),
}).strict();
export const marketInstallationSchema = marketFactsSchema.extend({
  instanceId: z.string().uuid(),
  id: name,
  title: name.optional(),
  version: name,
  platformRange: name,
  checksum: name,
  sourceLevel: marketSourceLevelSchema,
  acquisition: marketAcquisitionSchema.optional(),
  scope: marketScopeSchema,
  inputs: z.record(z.string(), marketInputTargetSchema.extend({
    inputType: name.optional(),
    objectType: name.optional(),
    usePoints: z.array(name).optional(),
  }).strict()),
}).strict();

export const marketApplicationExportRequestSchema = z.object({
  id: name,
  version: name,
  platformRange: name,
  title: name,
  description: name,
  sourceLevel: marketSourceLevelSchema,
  maintainer: z.object({ name, contact: name }).strict(),
  inputs: z.record(name, z.object({
    required: z.boolean(),
    title: name.optional(),
    names: z.record(name, name).optional(),
    disableWhenMissing: z.array(name).optional(),
  }).strict()).optional(),
}).strict();

export type MarketApplyRequest = z.infer<typeof marketApplyRequestSchema>;
export type MarketApplySourceRequest = z.infer<typeof marketApplySourceRequestSchema>;
export type MarketSourcePreflightRequest = z.infer<typeof marketSourcePreflightRequestSchema>;
export type MarketArchitecture = z.infer<typeof marketArchitectureSchema>;
export type MarketPluginRestartService = z.infer<typeof marketPluginRestartServiceSchema>;
export type MarketTargetPluginSpi = z.infer<typeof marketTargetPluginSpiSchema>;
export type MarketPluginRuntimeStatus = z.infer<typeof marketPluginRuntimeStatusSchema>;
export type MarketPluginPendingStatus = z.infer<typeof marketPluginPendingStatusSchema>;
export type MarketPluginRuntimeFact = z.infer<typeof marketPluginRuntimeFactSchema>;
export type MarketPluginRuntimeReport = z.infer<typeof marketPluginRuntimeReportSchema>;
export type MarketPostInstallTarget = z.infer<typeof marketPostInstallTargetSchema>;
export type MarketPostInstallGuidance = z.infer<typeof marketPostInstallGuidanceSchema>;
export type MarketCatalogCoordinate = z.infer<typeof marketCatalogCoordinateSchema>;
export type MarketCatalogPlanRequestBody = z.infer<typeof marketCatalogPlanRequestSchema>;
export type MarketSourceStatus = z.infer<typeof marketSourceStatusSchema>;
export type MarketSourceReasonCode = z.infer<typeof marketSourceReasonCodeSchema>;
export type MarketSourceState = z.infer<typeof marketSourceStateSchema>;
export type MarketBuiltinEntry = z.infer<typeof marketBuiltinEntrySchema>;
export type MarketBuiltinsFile = z.infer<typeof marketBuiltinsFileSchema>;
export type MarketPlatformUpgradePreflightRequest = z.infer<typeof marketPlatformUpgradePreflightRequestSchema>;
export type MarketUpgradeVerdict = z.infer<typeof marketUpgradeVerdictSchema>;
export type MarketUpgradeUnconfirmedFact = z.infer<typeof marketUpgradeUnconfirmedFactSchema>;
export type MarketUpgradeCandidate = z.infer<typeof marketUpgradeCandidateSchema>;
export type MarketUpgradeBuiltinHandoff = z.infer<typeof marketUpgradeBuiltinHandoffSchema>;
export type MarketUpgradePreflightRow = z.infer<typeof marketUpgradePreflightRowSchema>;
export type MarketPlatformUpgradePreflightResponse = z.infer<typeof marketPlatformUpgradePreflightResponseSchema>;
export type MarketScope = z.infer<typeof marketScopeSchema>;
export type MarketAcquisition = z.infer<typeof marketAcquisitionSchema>;
export type MarketInputTarget = z.infer<typeof marketInputTargetSchema>;
export type MarketInstallation = z.infer<typeof marketInstallationSchema>;
export type MarketFacts = z.infer<typeof marketFactsSchema>;
export type MarketArtifact = z.infer<typeof marketArtifactSchema>;
export type MarketChoices = z.infer<typeof marketChoicesSchema>;

export interface MarketIssue {
  code: string;
  message: string;
  input?: string;
  usePoints?: readonly string[];
  reference?: string;
  resolution?: string;
  entry?: { className: string; primaryKey: string };
}

export interface MarketInputCandidate {
  target: MarketInputTarget;
  label: string;
  version?: string;
  unavailable?: string;
}

export interface MarketInputPreflight {
  key: string;
  title: string;
  dependsOn?: readonly string[];
  type: "site" | "package";
  inputType?: string;
  constraints?: Readonly<Record<string, unknown>>;
  required: boolean;
  usePoints: readonly string[];
  disableWhenMissing?: readonly string[];
  candidates: readonly MarketInputCandidate[];
  selected?: MarketInputTarget;
  planned?: MarketArtifact;
}

export interface MarketPlanStep {
  artifact: MarketArtifact;
  title: string;
  description: string;
  scope: MarketScope;
  inputs: readonly MarketInputPreflight[];
  issues: readonly MarketIssue[];
  impacts: readonly MarketIssue[];
}

export type MarketPreflightResponse = readonly MarketPlanStep[];

export const marketInventorySchema = z.object({
  canRead: z.boolean(),
  canChange: z.boolean(),
  scope: marketScopeSchema,
  installations: z.array(marketInstallationSchema).nullable(),
  firstPublicationOptions: firstPublicationOptionsSchema.nullable(),
  pluginRuntime: marketPluginRuntimeReportSchema.optional(),
}).strict();

export interface MarketAccess {
  canRead: boolean;
  canChange: boolean;
  scope: MarketScope;
  installations: MarketInstallation[] | null;
}

export interface MarketPackageSummary extends MarketArtifact {
  kind: string;
  title: string;
  description: string;
}

export interface MarketPackageInspection {
  packages: MarketPackageSummary[];
  root: MarketArtifact | null;
}

export const marketExportPreviewSchema = z.object({
  defaults: z.object({
    id: name, version: name, title: name, description: z.string(), platformRange: z.string(),
    sourceLevel: marketSourceLevelSchema, maintainerName: z.string(),
  }).strict(),
  slots: z.array(z.object({
    key: name, title: name, inputType: name, constraints: z.record(z.unknown()),
    usePoints: z.array(name), disableableUsePoints: z.array(name),
  }).strict()),
}).strict();
export type MarketExportPreview = z.infer<typeof marketExportPreviewSchema>;

export interface MarketInstallationsResponse {
  scope: MarketScope;
  installations: MarketInstallation[];
}

export interface MarketUninstallPreflight {
  installation: MarketInstallation;
  issues: readonly MarketIssue[];
  impacts: readonly MarketIssue[];
}

export interface MarketDependencyConstraint {
  from: MarketArtifact;
  input: string;
  versionRange: string;
  scopes: readonly MarketScope["kind"][];
  uses: readonly string[];
}

export interface MarketDependencyConflictDetails {
  id: string;
  constraints: readonly MarketDependencyConstraint[];
}

export interface MarketApplyResponse {
  completed: readonly MarketInstallReceipt[];
}

export interface MarketInstallReceipt {
  installation: MarketInstallation;
  restartRequired: boolean;
  guidance?: MarketPostInstallGuidance;
}

export interface MarketDeploymentSourcesResponse {
  publicConfigured: boolean;
  privateConfigured: boolean;
  platformVersion: string;
  platformCoreVersion: string | null;
  canChange?: boolean;
}

export interface MarketUpgradeCandidateSummary {
  source: z.infer<typeof marketSourceLevelSchema>;
  version: string;
  platformRange: string;
  title: string;
  description: string;
  compatible: boolean | null;
}

export interface MarketUpgradeCandidatesResponse {
  installation: MarketInstallation;
  recommendedVersion: string | null;
  candidates: readonly MarketUpgradeCandidateSummary[];
  sourceErrors: readonly string[];
}

export interface MarketUninstallReceipt {
  instanceId: string;
  restartRequired: boolean;
  guidance?: MarketPostInstallGuidance;
}

export interface MarketOperationErrorResponse {
  success: false;
  error: PlatformErrorBody;
  details?: MarketDependencyConflictDetails | {
    cycle: readonly MarketArtifact[];
  } | {
    completed: readonly MarketInstallReceipt[];
    failed: MarketArtifact;
    ownerApplied: boolean;
  } | {
    plan: readonly MarketPlanStep[];
  } | MarketUninstallPreflight;
}
