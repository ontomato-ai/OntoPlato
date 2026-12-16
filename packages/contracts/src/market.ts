import { z } from "zod";
import type { PlatformErrorBody } from "./error-body";
import { firstPublicationAccessSchema } from "./object-publication";

export const MARKET_PATH = "/api/market";
export const MARKET_ROUTES = {
  installations: "/installations",
  preflight: "/preflight",
  apply: "/apply",
  uninstallPreflight: "/installations/:instanceId/uninstall-preflight",
  uninstall: "/installations/:instanceId",
  exportApplication: "/applications/:appId/export",
  transferApplication: "/applications/:appId/local-maintenance",
} as const;

const name = z.string().min(1);
export const marketScopeKindSchema = z.enum(["deployment", "domain"]);
export const marketScopeSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("deployment") }).strict(),
  z.object({ kind: z.literal("domain"), domainId: name }).strict(),
]);
export const marketSourceLevelSchema = z.enum(["public", "private"]);
export const marketAcquisitionSchema = z.enum(["file", "source"]);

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
    disableWhenMissing: z.array(name).optional(),
  }).strict()).optional(),
}).strict();

export type MarketApplyRequest = z.infer<typeof marketApplyRequestSchema>;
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
}

export interface MarketInputPreflight {
  key: string;
  type: "site" | "package";
  inputType?: string;
  constraints?: Readonly<Record<string, unknown>>;
  required: boolean;
  usePoints: readonly string[];
  disableWhenMissing?: readonly string[];
  candidates: readonly MarketInputTarget[];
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
