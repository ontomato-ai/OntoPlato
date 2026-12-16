import { z } from "zod";
import type { PlatformErrorBody } from "./error-body";
import { firstPublicationAccessSchema, firstPublicationOptionsSchema } from "./object-publication";

export const MARKET = "platform:Market";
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
  sources: "/sources",
  catalog: "/catalog",
  catalogEntry: "/catalog/:source/:id",
  catalogPlan: "/catalog/plan",
  catalogDownload: "/catalog/download",
  catalogPreflight: "/catalog/preflight",
  catalogApply: "/catalog/apply",
  inspect: "/inspect",
  preflight: "/preflight",
  apply: "/apply",
  uninstallPreflight: "/installations/:instanceId/uninstall-preflight",
  uninstall: "/installations/:instanceId",
  exportApplication: "/applications/:appId/export",
  previewApplicationExport: "/applications/:appId/export-preview",
  transferApplication: "/applications/:appId/local-maintenance",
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
  versions: z.record(marketIdSchema, name).optional(),
  includeOptional: z.boolean().optional(),
}).strict();

const trimmedText = z.string().min(1).refine(value => value.trim() === value && value.length > 0);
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
export const marketBuiltinsFileSchema = z.object({
  builtins: z.array(marketBuiltinEntrySchema),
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
const sourceOperation = operation.extend({
  source: marketSourceLevelSchema,
  coordinates: z.array(marketCatalogCoordinateSchema).min(1),
});
export const marketApplySourceRequestSchema = z.discriminatedUnion("operation", [
  sourceOperation.extend({ operation: z.literal("install") }).strict(),
  sourceOperation.extend({ operation: z.literal("upgrade"), instanceId: z.string().uuid() }).strict(),
]);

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
  acquisition: marketAcquisitionSchema,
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
export type MarketCatalogCoordinate = z.infer<typeof marketCatalogCoordinateSchema>;
export type MarketCatalogPlanRequestBody = z.infer<typeof marketCatalogPlanRequestSchema>;
export type MarketSourceStatus = z.infer<typeof marketSourceStatusSchema>;
export type MarketSourceReasonCode = z.infer<typeof marketSourceReasonCodeSchema>;
export type MarketSourceState = z.infer<typeof marketSourceStateSchema>;
export type MarketBuiltinEntry = z.infer<typeof marketBuiltinEntrySchema>;
export type MarketBuiltinsFile = z.infer<typeof marketBuiltinsFileSchema>;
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
    id: name, version: name, title: name, description: z.string(), platformRange: name,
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
}

export interface MarketUninstallReceipt {
  instanceId: string;
  restartRequired: boolean;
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
