import { z } from "zod";
import {
  marketIdSchema,
  marketPluginPendingStatusSchema,
  marketPluginRuntimeStatusSchema,
  marketSourceLevelSchema,
} from "./market";

const identityRoot = "/internal/platform/identity-plugins/market";
export const JAVA_IDENTITY_PLUGIN_MARKET_PATHS = {
  runtime: identityRoot + "/runtime",
  preflight: identityRoot + "/preflight",
  save: identityRoot + "/save",
  uninstallPreflight: identityRoot + "/uninstall-preflight",
  delete: identityRoot + "/delete",
} as const;

const adapterRoot = "/internal/platform/data-adapters/market";
export const JAVA_DATA_ADAPTER_MARKET_PATHS = {
  runtime: adapterRoot + "/runtime",
  preflight: adapterRoot + "/preflight",
  save: adapterRoot + "/save",
  uninstallPreflight: adapterRoot + "/uninstall-preflight",
  delete: adapterRoot + "/delete",
} as const;

const text = z.string().min(1);

export const javaPluginIssueSchema = z.object({
  code: text,
  message: text,
  reference: text.nullish(),
  resolution: text.nullish(),
  params: z.record(z.string()).nullish(),
});

export const javaPluginRuntimeStatusSchema = z.object({
  kind: z.enum(["identity-plugin", "data-adapter"]),
  pluginId: text,
  runtimeStatus: marketPluginRuntimeStatusSchema,
  nativeStatus: text.nullish(),
  loadedMarketId: marketIdSchema.nullish(),
  loadedVersion: text.nullish(),
  loadedChecksum: text.nullish(),
  jarName: text.nullish(),
  declaredApiVersion: text.nullish(),
  expectedApiVersion: z.number().int().positive(),
  failureReason: text.nullish(),
  capabilities: z.array(text).nullish(),
  adapterTypes: z.array(text).nullish(),
  pendingStatus: marketPluginPendingStatusSchema.nullish().transform(value => value ?? null),
  diskPresent: z.boolean(),
  diskMarketId: marketIdSchema.nullish(),
  diskVersion: text.nullish(),
  diskChecksum: text.nullish(),
  diskDeclaredApiVersion: text.nullish(),
  diskDeclaredApiVersions: z.array(text).nullish(),
  diskMissingApiVersionHeader: z.boolean().nullish(),
  diskTitle: text.nullish(),
  diskPlatformRange: text.nullish(),
  diskSourceLevel: marketSourceLevelSchema.nullish(),
  diskProvides: z.array(text).nullish(),
  restartRequired: z.boolean(),
});

export const javaIdentityPluginRuntimeReportSchema = z.object({
  expectedApiVersion: z.number().int().positive(),
  plugins: z.array(javaPluginRuntimeStatusSchema),
});

export const javaDataAdapterRuntimeReportSchema = z.object({
  expectedApiVersion: z.number().int().positive(),
  builtInTypes: z.array(text),
  plugins: z.array(javaPluginRuntimeStatusSchema),
});

export const javaIdentityPluginPreflightResultSchema = z.object({
  pluginId: text,
  jarName: text.nullish(),
  declaredApiVersion: text.nullish(),
  expectedApiVersion: z.number().int().positive(),
  providerClasses: z.array(text),
  configuredInYaml: z.boolean(),
  configuredCapabilities: z.array(text),
  issues: z.array(javaPluginIssueSchema),
  impacts: z.array(javaPluginIssueSchema),
});

export const javaDataAdapterPreflightResultSchema = z.object({
  pluginDir: text,
  jarName: text.nullish(),
  declaredApiVersion: text.nullish(),
  expectedApiVersion: z.number().int().positive(),
  providerTypes: z.array(text),
  issues: z.array(javaPluginIssueSchema),
  impacts: z.array(javaPluginIssueSchema),
});

export const javaIdentityPluginUninstallPreflightSchema = z.object({
  pluginId: text,
  issues: z.array(javaPluginIssueSchema),
  impacts: z.array(javaPluginIssueSchema),
});

export const javaDataAdapterUninstallPreflightSchema = z.object({
  pluginDir: text,
  providerTypes: z.array(text),
  issues: z.array(javaPluginIssueSchema),
  impacts: z.array(javaPluginIssueSchema),
});

export type JavaPluginIssue = z.infer<typeof javaPluginIssueSchema>;
export type JavaPluginRuntimeStatus = z.infer<typeof javaPluginRuntimeStatusSchema>;
