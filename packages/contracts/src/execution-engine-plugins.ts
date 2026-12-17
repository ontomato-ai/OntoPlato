import { z } from "zod";
import {
  MARKET_PACKAGE_BYTE_LIMIT,
  marketArchitectureSchema,
  marketIdSchema,
  marketPluginPendingStatusSchema,
  marketPluginRuntimeStatusSchema,
  marketSourceLevelSchema,
  type MarketArchitecture,
} from "./market";

export const ENGINE_PLUGIN_PAYLOAD_PREFIX = "payload/";
export const ENGINE_PLUGIN_DECLARATION_PATH = "payload/adapter.json";
export const ENGINE_PLUGIN_ENTRY_PATH = "payload/index.mjs";
export const ENGINE_PLUGIN_SANDBOX_DIR = "/opt/ontoplato-engine";
export const ENGINE_PLUGIN_MAX_PACKAGE_BYTES = MARKET_PACKAGE_BYTE_LIMIT;

const enginePluginsRoot = "/v1/engine-plugins";
export const RUNTIME_ENGINE_PLUGIN_PATHS = {
  runtime: `${enginePluginsRoot}/runtime`,
  preflight: `${enginePluginsRoot}/preflight`,
  stage: `${enginePluginsRoot}/stage`,
  uninstallPreflight: `${enginePluginsRoot}/uninstall-preflight`,
  uninstall: `${enginePluginsRoot}/uninstall`,
} as const;

const text = z.string().min(1);
const trimmedText = text.refine((value) => value.trim() === value && value.length > 0);
export const enginePluginChecksumSchema = z.string().regex(/^sha256:[a-f0-9]{64}$/u);

export const executionEngineIdSchema = z
  .string()
  .regex(/^[a-z0-9][a-z0-9-]{0,62}$/u, "Expected a lowercase alphanumeric execution engine identifier");

export const executionEngineRevisionIdSchema = z
  .string()
  .regex(/^[a-z0-9][a-z0-9._-]{0,127}$/u, "Expected a safe revision identifier")
  .refine((value) => !value.includes(".."), "Revision identifier must not contain '..'");

/** Map Node/OS architecture names (`x64`/`amd64`, `arm64`/`aarch64`) to the market architecture vocabulary. */
export function resolveRuntimeArchitecture(arch: string): MarketArchitecture | null {
  const normalized = arch.trim().toLowerCase();
  if (normalized === "x64" || normalized === "amd64") return "amd64";
  if (normalized === "arm64" || normalized === "aarch64") return "arm64";
  return null;
}

/** Static adapter metadata inside `payload/adapter.json`. Entrypoint is fixed to `payload/index.mjs`. */
export const executionEngineAdapterDeclarationSchema = z.object({
  apiVersion: z.number().int().positive(),
  engineId: executionEngineIdSchema,
  displayName: trimmedText.refine((value) => value.length <= 120, "displayName must be at most 120 characters"),
  architectures: z
    .array(marketArchitectureSchema)
    .min(1)
    .refine((items) => new Set(items).size === items.length, "Duplicate architecture declaration")
    .optional(),
}).strict();

export const enginePluginIssueSchema = z.object({
  code: text,
  message: text,
  reference: text.nullish(),
  resolution: text.nullish(),
  params: z.record(z.string()).nullish(),
}).strict();

export const enginePluginVersionRecordSchema = z.object({
  revisionId: executionEngineRevisionIdSchema,
  marketId: marketIdSchema,
  version: text,
  platformRange: text,
  sourceLevel: marketSourceLevelSchema,
  checksum: enginePluginChecksumSchema,
  title: text,
  apiVersion: z.number().int().positive(),
  displayName: text,
  architectures: z.array(marketArchitectureSchema).min(1).optional(),
  stagedAt: z.string().datetime({ offset: true }),
}).strict();

export const enginePluginSlotSchema = z.object({
  engineId: executionEngineIdSchema,
  active: enginePluginVersionRecordSchema.nullable(),
  next: enginePluginVersionRecordSchema.nullable(),
  pendingRemove: z.boolean(),
}).strict();

export const enginePluginRuntimeStatusSchema = z.object({
  kind: z.literal("execution-engine-adapter"),
  engineId: executionEngineIdSchema,
  displayName: text.optional(),
  runtimeStatus: marketPluginRuntimeStatusSchema,
  loadedMarketId: marketIdSchema.optional(),
  loadedVersion: text.optional(),
  loadedChecksum: enginePluginChecksumSchema.optional(),
  declaredApiVersion: text.optional(),
  expectedApiVersion: z.number().int().positive(),
  architectures: z.array(marketArchitectureSchema).optional(),
  failureReason: text.optional(),
  pendingStatus: marketPluginPendingStatusSchema.nullable(),
  diskPresent: z.boolean(),
  diskMarketId: marketIdSchema.optional(),
  diskVersion: text.optional(),
  diskPlatformRange: text.optional(),
  diskSourceLevel: marketSourceLevelSchema.optional(),
  diskChecksum: enginePluginChecksumSchema.optional(),
  diskTitle: text.optional(),
  diskDeclaredApiVersion: text.optional(),
  diskArchitectures: z.array(marketArchitectureSchema).optional(),
  restartRequired: z.boolean(),
  restartService: z.literal("agent-runtime"),
}).strict();

export const enginePluginRuntimeReportSchema = z.object({
  expectedApiVersion: z.number().int().positive(),
  runtimeArchitecture: marketArchitectureSchema.nullable(),
  builtInEngines: z.array(executionEngineIdSchema),
  plugins: z.array(enginePluginRuntimeStatusSchema),
}).strict();

export const enginePluginTransferQuerySchema = z.object({
  operation: z.enum(["install", "upgrade"]).default("install"),
  expectedMarketId: marketIdSchema.optional(),
  expectedVersion: text.optional(),
  expectedChecksum: enginePluginChecksumSchema.optional(),
  expectedEngineId: executionEngineIdSchema.optional(),
}).strict();

export const enginePluginPreflightResultSchema = z.object({
  engineId: executionEngineIdSchema,
  displayName: text,
  marketId: marketIdSchema,
  version: text,
  platformRange: text,
  sourceLevel: marketSourceLevelSchema,
  checksum: enginePluginChecksumSchema,
  title: text,
  declaredApiVersion: z.number().int().positive(),
  expectedApiVersion: z.number().int().positive(),
  architectures: z.array(marketArchitectureSchema).optional(),
  runtimeArchitecture: marketArchitectureSchema.nullable(),
  issues: z.array(enginePluginIssueSchema),
  impacts: z.array(enginePluginIssueSchema),
}).strict();

export const enginePluginStageResultSchema = z.object({
  engineId: executionEngineIdSchema,
  displayName: text,
  marketId: marketIdSchema,
  version: text,
  checksum: enginePluginChecksumSchema,
  slot: enginePluginSlotSchema,
  pendingStatus: marketPluginPendingStatusSchema,
  restartRequired: z.boolean(),
  restartService: z.literal("agent-runtime"),
}).strict();

export const enginePluginUninstallPreflightRequestSchema = z.object({
  engineId: executionEngineIdSchema,
  expectedMarketId: marketIdSchema.optional(),
}).strict();

export const enginePluginUninstallPreflightResultSchema = z.object({
  engineId: executionEngineIdSchema,
  blockingRunCount: z.number().int().nonnegative(),
  historicalSessionCount: z.number().int().nonnegative(),
  issues: z.array(enginePluginIssueSchema),
  impacts: z.array(enginePluginIssueSchema),
}).strict();

export const enginePluginUninstallRequestSchema = z.object({
  engineId: executionEngineIdSchema,
  expectedMarketId: marketIdSchema.optional(),
}).strict();

export const enginePluginUninstallResultSchema = z.object({
  engineId: executionEngineIdSchema,
  slot: enginePluginSlotSchema.nullable(),
  pendingStatus: marketPluginPendingStatusSchema.nullable(),
  restartRequired: z.boolean(),
  restartService: z.literal("agent-runtime"),
}).strict();

export type ExecutionEngineAdapterDeclaration = z.infer<typeof executionEngineAdapterDeclarationSchema>;
export type EnginePluginIssue = z.infer<typeof enginePluginIssueSchema>;
export type EnginePluginVersionRecord = z.infer<typeof enginePluginVersionRecordSchema>;
export type EnginePluginSlot = z.infer<typeof enginePluginSlotSchema>;
export type EnginePluginRuntimeStatus = z.infer<typeof enginePluginRuntimeStatusSchema>;
export type EnginePluginRuntimeReport = z.infer<typeof enginePluginRuntimeReportSchema>;
export type EnginePluginTransferQuery = z.infer<typeof enginePluginTransferQuerySchema>;
export type EnginePluginPreflightResult = z.infer<typeof enginePluginPreflightResultSchema>;
export type EnginePluginStageResult = z.infer<typeof enginePluginStageResultSchema>;
export type EnginePluginUninstallPreflightRequest = z.infer<typeof enginePluginUninstallPreflightRequestSchema>;
export type EnginePluginUninstallPreflightResult = z.infer<typeof enginePluginUninstallPreflightResultSchema>;
export type EnginePluginUninstallRequest = z.infer<typeof enginePluginUninstallRequestSchema>;
export type EnginePluginUninstallResult = z.infer<typeof enginePluginUninstallResultSchema>;
