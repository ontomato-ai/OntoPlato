import { z } from "zod";
import { applicationAssetDigestSchema, applicationAssetPathSchema } from "./application-assets";
import { componentPackageNameSchema } from "./component-packages";
import { componentReferenceIdSchema } from "./component-reference";
import { domainPackageAssetRequestSchema, domainPackageResolveRequestSchema } from "./domain-component-packages";
import { PANEL_LIVE_READS_PATH, PANEL_NESTED_READ_PATH, PANEL_READ_BATCH_PATH, productPanelNestedReadRequestSchema } from "./panel-host";
import { applicationOpenResponseSchema } from "./product-panels";

export const APPLICATION_SHARE_HEADER = "X-Ontomato-Share";
export const APPLICATION_SHARE_DOCUMENT = "/share";
export const APPLICATION_SHARE_API = "/api/shared";
export const applicationShareReadPaths = {
  open: "/open",
  nested: PANEL_NESTED_READ_PATH,
  read: "/product-panels/read",
  batch: PANEL_READ_BATCH_PATH,
  live: PANEL_LIVE_READS_PATH,
  asset: "/assets",
  platformPackage: "/component-packages/platform",
  resolvePackage: "/component-packages/resolve",
  packageAsset: "/component-packages/asset",
} as const;
export const APPLICATION_SHARE_CREATE_PATH = "/api/data-query/platform/share-links";
export const APPLICATION_SHARE_OPTIONS_PATH = `${APPLICATION_SHARE_CREATE_PATH}/options`;
export const applicationShareRevokeInputSchema = z.object({ id: z.string().trim().min(1) }).strict();

export const applicationShareCreateSchema = z.object({
  applicationId: z.string().min(1),
  startAddress: z.string().min(1),
  executionUserId: z.string().min(1).optional(),
  expiresAt: z.number().int().nullable(),
});
export const applicationShareLinkSchema = applicationShareCreateSchema.extend({
  id: z.string(),
  domainId: z.string(),
  creatorId: z.string(),
  executionUserId: z.string(),
  createdAt: z.number().int(),
  revokedAt: z.number().int().nullable(),
  accessCount: z.number().int().nonnegative(),
  lastAccessAt: z.number().int().nullable(),
});
export const applicationShareCreatedSchema = z.object({
  link: applicationShareLinkSchema,
  token: z.string().regex(/^[A-Za-z0-9_-]{43}$/u),
});
export const applicationShareOptionsSchema = z.object({
  canSelectOther: z.boolean(),
  hasMore: z.boolean(),
  users: z.array(z.object({ id: z.string(), name: z.string() })),
});

export const applicationShareOpenSchema = applicationOpenResponseSchema.omit({ pageSkillContext: true }).extend({
  startAddress: z.string().optional(),
});
export const applicationSharedPanelSchema = productPanelNestedReadRequestSchema.extend({
  memberPath: productPanelNestedReadRequestSchema.shape.memberPath.optional(),
});
export const applicationSharedAssetSchema = z.object({
  panel: applicationSharedPanelSchema,
  path: applicationAssetPathSchema,
  digest: applicationAssetDigestSchema,
}).strict();
export const applicationSharedPlatformPackageSchema = z.object({
  panel: applicationSharedPanelSchema,
  name: componentPackageNameSchema,
  componentIds: z.array(componentReferenceIdSchema).min(1).max(200),
}).strict();
export const applicationSharedPackageResolveSchema = domainPackageResolveRequestSchema.extend({
  panel: applicationSharedPanelSchema,
});
export const applicationSharedPackageAssetSchema = domainPackageAssetRequestSchema.extend({
  panel: applicationSharedPanelSchema,
});

export type ApplicationSharedPanel = z.infer<typeof applicationSharedPanelSchema>;
