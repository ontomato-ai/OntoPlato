import { z } from "zod";
import { runtimeRelativePathSchema } from "./agent-runtime-values";
import { appsSdkBuildSchema } from "./apps-sdk";
import { componentPackageNameSchema, domainPackageReleaseSchema } from "./component-packages";
import { domainPackageComponentIdSchema } from "./component-reference";
import { domainPackageAssetRequestSchema, domainPackageResolveRequestSchema } from "./domain-component-packages";
import { JAVA_PRODUCT_STORAGE_BASE_PATH } from "./java-product-storage";
import { firstPublicationAccessSchema } from "./object-publication";

const root = JAVA_PRODUCT_STORAGE_BASE_PATH + "/component-packages";
export const JAVA_COMPONENT_PACKAGE_PATHS = {
  list: root + "/list",
  prepare: root + "/prepare",
  save: root + "/save",
  delete: root + "/delete",
  resolve: root + "/resolve",
  asset: root + "/asset",
  marketSave: root + "/market/save",
  marketDelete: root + "/market/delete",
  marketAdopt: root + "/market/adopt",
} as const;

export const JAVA_SKILL_MARKET_PATHS = {
  save: JAVA_PRODUCT_STORAGE_BASE_PATH + "/skills/market/save",
  delete: JAVA_PRODUCT_STORAGE_BASE_PATH + "/skills/market/delete",
  adopt: JAVA_PRODUCT_STORAGE_BASE_PATH + "/skills/market/adopt",
} as const;

const domainId = z.string().min(1);
const digest = appsSdkBuildSchema.shape.digest;

export const javaPackagePrepareRequestSchema = z.object({
  domainId,
  name: componentPackageNameSchema,
  operation: z.enum(["install", "delete"]),
  publicationAccess: firstPublicationAccessSchema.optional(),
}).strict();
export const javaPackagePrepareResponseSchema = z.object({
  current: domainPackageReleaseSchema.nullable(),
}).strict();

/** Metadata of the multipart save. Each files part uses its package-relative path as filename. */
export const javaPackageSaveMetadataSchema = z.object({
  domainId,
  expectedDigest: digest.nullable(),
  release: domainPackageReleaseSchema,
  memberFiles: z.record(domainPackageComponentIdSchema, z.array(runtimeRelativePathSchema)),
  publicationAccess: firstPublicationAccessSchema.optional(),
}).strict();
export type JavaPackageSaveMetadata = z.infer<typeof javaPackageSaveMetadataSchema>;

export const javaPackageDeleteRequestSchema = z.object({
  domainId,
  name: componentPackageNameSchema,
  expectedDigest: digest,
}).strict();
export const javaPackageResolveRequestSchema = domainPackageResolveRequestSchema.extend({ domainId });
export const javaPackageAssetRequestSchema = domainPackageAssetRequestSchema.extend({ domainId });

const platformRoot = JAVA_PRODUCT_STORAGE_BASE_PATH + "/platform-component-packages";
export const JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS = {
  list: platformRoot + "/list",
  get: platformRoot + "/get",
  save: platformRoot + "/save",
  delete: platformRoot + "/delete",
  marketSave: platformRoot + "/market/save",
  marketDelete: platformRoot + "/market/delete",
  marketAdopt: platformRoot + "/market/adopt",
} as const;

export const javaDomainPackageListRequestSchema = z.object({
  domainId,
}).strict();
export const javaDomainPackageListResponseSchema = z.object({
  releases: z.array(domainPackageReleaseSchema),
}).strict();

export const javaPlatformPackageGetRequestSchema = z.object({
  name: componentPackageNameSchema,
}).strict();
export const javaPlatformPackageGetResponseSchema = z.object({
  release: domainPackageReleaseSchema.nullable(),
}).strict();
export const javaPlatformPackageListResponseSchema = z.object({
  releases: z.array(domainPackageReleaseSchema),
}).strict();
export const javaPlatformPackageSaveRequestSchema = z.object({
  expectedDigest: digest.nullable(),
  release: domainPackageReleaseSchema,
}).strict();
export const javaPlatformPackageDeleteRequestSchema = z.object({
  name: componentPackageNameSchema,
  expectedDigest: digest,
}).strict();
