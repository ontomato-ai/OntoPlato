import { z } from "zod";

export const objectPermissionKindSchema = z.enum([
  "PANEL",
  "PROJECTION",
  "COMPONENT",
  "AGENT",
  "METRIC",
  "READ_FUNCTION",
  "TRIGGER",
  "ACTION",
  "WORKFLOW",
  "WRITE_FUNCTION",
  "APPLICATION",
]);
export type ObjectPermissionKind = z.infer<typeof objectPermissionKindSchema>;

export const objectPermissionWildcardKindSchema = z.enum([
  "ENTRY",
  ...objectPermissionKindSchema.options,
]);
export type ObjectPermissionWildcardKind = z.infer<typeof objectPermissionWildcardKindSchema>;

export const objectPermissionVerbSchema = z.enum([
  "ENTER",
  "USE",
  "VIEW",
  "EDIT",
  "EXECUTE",
]);
export type ObjectPermissionVerb = z.infer<typeof objectPermissionVerbSchema>;

export const wildcardObjectGrantSchema = z.object({
  kind: objectPermissionWildcardKindSchema,
  targetKey: z.string().min(1),
  verb: objectPermissionVerbSchema,
}).strict();
export type WildcardObjectGrant = z.infer<typeof wildcardObjectGrantSchema>;

export const wildcardSourceRowSchema = z.object({
  policyId: z.string().min(1),
  roleId: z.string().nullable().optional(),
  targetKey: z.string().min(1),
  label: z.string(),
}).strict();
export type WildcardSourceRow = z.infer<typeof wildcardSourceRowSchema>;

export const objectPermissionGrantScopeKindSchema = z.enum([
  "all",
  "initiated_by_self",
  "assigned_to_self",
  "self_organization",
  "self_subtree",
  "self_descendants",
]);

export const objectPermissionGrantScopeSchema = z.object({
  kind: objectPermissionGrantScopeKindSchema,
  className: z.string().nullable().optional(),
  field: z.string().nullable().optional(),
}).strict();
export type ObjectPermissionGrantScope = z.infer<typeof objectPermissionGrantScopeSchema>;

export const objectPermissionLevelOptionSchema = z.object({
  id: z.string(),
  label: z.string(),
}).strict();

export const objectPermissionScopeOptionSchema = z.object({
  id: objectPermissionGrantScopeKindSchema,
  label: z.string(),
}).strict();

export const objectPermissionKindDescriptorSchema = z.object({
  kind: objectPermissionKindSchema,
  label: z.string(),
  levels: z.array(objectPermissionLevelOptionSchema),
  action: z.boolean(),
  supportsDomainWide: z.boolean(),
}).strict();

export const objectPermissionVocabularySchema = z.object({
  kinds: z.array(objectPermissionKindDescriptorSchema),
  kindLabels: z.record(z.string(), z.string()),
  verbLabels: z.record(z.string(), z.string()),
  scopes: z.array(objectPermissionScopeOptionSchema),
  scopeLabels: z.record(z.string(), z.string()),
  categories: z.record(z.string(), z.string()),
  sources: z.record(z.string(), z.string()),
  labels: z.record(z.string(), z.string()),
}).strict();
export type ObjectPermissionVocabulary = z.infer<typeof objectPermissionVocabularySchema>;

export const objectPermissionDomainWideSummarySchema = z.object({
  supported: z.boolean(),
  enabled: z.boolean(),
  level: z.string().nullable().optional(),
  levelLabel: z.string().nullable().optional(),
  scope: objectPermissionGrantScopeSchema.nullable().optional(),
  scopeLabel: z.string().nullable().optional(),
  statusLabel: z.string(),
}).strict();

export const objectPermissionMySummarySchema = z.object({
  hasAccess: z.boolean(),
  level: z.string().nullable().optional(),
  levelLabel: z.string(),
  executeScopes: z.array(objectPermissionGrantScopeSchema).nullable().optional(),
  edit: z.boolean().nullable().optional(),
}).strict();

export const objectPermissionSummarySchema = z.object({
  kind: objectPermissionKindSchema,
  kindLabel: z.string(),
  id: z.string(),
  name: z.string(),
  domainWide: objectPermissionDomainWideSummarySchema,
  myPermission: objectPermissionMySummarySchema,
}).strict();
export type ObjectPermissionSummary = z.infer<typeof objectPermissionSummarySchema>;

export const objectPermissionSummariesResponseSchema = z.object({
  items: z.array(objectPermissionSummarySchema),
}).strict();

const objectPermissionRoleRefSchema = z.object({
  id: z.string(),
  name: z.string(),
}).strict();

const objectPermissionEntryRefSchema = z.object({
  id: z.string(),
  label: z.string(),
}).strict();

const objectPermissionAuthorRefSchema = z.object({
  id: z.string(),
  name: z.string(),
}).strict();

const objectPermissionApplicationRefSchema = z.object({
  id: z.string(),
  name: z.string(),
}).strict();

export const objectPermissionGrantSourceRowSchema = z.object({
  targetKey: z.string().min(1),
  verb: objectPermissionVerbSchema,
  scope: objectPermissionGrantScopeSchema.nullable().optional(),
  readOnly: z.boolean(),
  covered: z.boolean(),
}).strict();
export type ObjectPermissionGrantSourceRow = z.infer<typeof objectPermissionGrantSourceRowSchema>;

export const objectPermissionDomainWideRowSchema = z.object({
  supported: z.boolean(),
  enabled: z.boolean(),
  level: z.string().nullable().optional(),
  levelLabel: z.string(),
  scope: objectPermissionGrantScopeSchema.nullable().optional(),
  scopes: z.array(objectPermissionGrantScopeSchema).nullable().optional(),
  scopeLabel: z.string().nullable().optional(),
  affectedUserCount: z.number().int().min(0),
  hint: z.string().nullable().optional(),
  grantSources: z.array(objectPermissionGrantSourceRowSchema).optional(),
}).strict();

export const objectPermissionAuthorRowSchema = z.object({
  authors: z.array(objectPermissionAuthorRefSchema),
  levelLabel: z.string(),
  userCount: z.number().int().min(0),
  owner: objectPermissionAuthorRefSchema.nullable().optional(),
  coauthors: z.array(objectPermissionAuthorRefSchema).optional(),
  canEditCoauthors: z.boolean().optional(),
  inheritedFromApplication: objectPermissionApplicationRefSchema.nullable().optional(),
  inheritedAuthors: z.array(objectPermissionAuthorRefSchema).optional(),
}).strict();

export const objectPermissionPolicyGrantRowSchema = z.object({
  policyId: z.string(),
  policyName: z.string(),
  level: z.string().nullable().optional(),
  levelLabel: z.string(),
  execute: z.boolean().nullable().optional(),
  scope: objectPermissionGrantScopeSchema.nullable().optional(),
  scopes: z.array(objectPermissionGrantScopeSchema).nullable().optional(),
  scopeLabel: z.string().nullable().optional(),
  edit: z.boolean().nullable().optional(),
  roles: z.array(objectPermissionRoleRefSchema),
  affectedUserCount: z.number().int().min(0),
  entries: z.array(objectPermissionEntryRefSchema),
  grantSources: z.array(objectPermissionGrantSourceRowSchema).optional(),
}).strict();

export const objectPermissionCandidatePolicySchema = z.object({
  id: z.string(),
  name: z.string(),
  roles: z.array(objectPermissionRoleRefSchema),
  affectedUserCount: z.number().int().min(0),
}).strict();

export const objectPermissionActionTargetMetaSchema = z.object({
  className: z.string(),
  keyField: z.string().nullable().optional(),
}).strict();

export const objectPermissionDetailSchema = z.object({
  kind: objectPermissionKindSchema,
  kindLabel: z.string(),
  id: z.string(),
  name: z.string(),
  canManage: z.boolean(),
  kindDescriptor: objectPermissionKindDescriptorSchema,
  scopes: z.array(objectPermissionScopeOptionSchema),
  labels: z.record(z.string(), z.string()),
  domainWide: objectPermissionDomainWideRowSchema,
  authorRow: objectPermissionAuthorRowSchema.nullable().optional(),
  policies: z.array(objectPermissionPolicyGrantRowSchema),
  candidatePolicies: z.array(objectPermissionCandidatePolicySchema),
  actionTarget: objectPermissionActionTargetMetaSchema.nullable().optional(),
}).strict();
export type ObjectPermissionDetail = z.infer<typeof objectPermissionDetailSchema>;

export const objectPermissionChangeInputSchema = z.object({
  kind: objectPermissionKindSchema,
  id: z.string().trim().min(1),
  action: z.enum(["setDomainWide", "setPolicyGrant", "removePolicyGrant"]),
  policyId: z.string().trim().min(1).nullable().optional(),
  level: z.enum(["USE", "VIEW", "EDIT"]).nullable().optional(),
  enabled: z.boolean().nullable().optional(),
  execute: z.boolean().nullable().optional(),
  scope: objectPermissionGrantScopeSchema.nullable().optional(),
  scopes: z.array(objectPermissionGrantScopeSchema).nullable().optional(),
  edit: z.boolean().nullable().optional(),
}).strict();
export type ObjectPermissionChangeInput = z.infer<typeof objectPermissionChangeInputSchema>;

export const objectPermissionChangeResultSchema = z.object({
  kind: objectPermissionKindSchema,
  id: z.string(),
  policyId: z.string(),
  action: z.string(),
  changed: z.boolean(),
}).strict();
export type ObjectPermissionChangeResult = z.infer<typeof objectPermissionChangeResultSchema>;

export const objectCoauthorUpdateInputSchema = z.object({
  kind: objectPermissionKindSchema,
  id: z.string().trim().min(1),
  coauthorIds: z.array(z.string().trim().min(1)),
}).strict();
export type ObjectCoauthorUpdateInput = z.infer<typeof objectCoauthorUpdateInputSchema>;

export const objectCoauthorUpdateResultSchema = z.object({
  kind: objectPermissionKindSchema,
  id: z.string(),
  coauthorIds: z.array(z.string()),
  authorRow: objectPermissionAuthorRowSchema.nullable().optional(),
}).strict();
export type ObjectCoauthorUpdateResult = z.infer<typeof objectCoauthorUpdateResultSchema>;

export const objectPermissionDetailShape = {
  id: "platform:PermissionPolicy/ObjectPermissions",
  schema: objectPermissionDetailSchema,
  replaces: ["objectPermissions"],
  meaning: "The authorization owner's unified object-permission detail: domain-wide setting, author rows, policy grants with impact and entry provenance, and candidate policies.",
} as const;
