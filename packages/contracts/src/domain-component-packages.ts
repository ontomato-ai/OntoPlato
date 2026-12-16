import { z } from "zod";
import { workbenchManagement, workbenchRoutePath } from "./workbench-management";
import { runtimeRelativePathSchema } from "./agent-runtime-values";
import { appsSdkBuildSchema } from "./apps-sdk";
import {
  componentPackageInstallRequestSchema, componentPackageNameSchema, resolvedDomainPackageSchema,
} from "./component-packages";
import { domainPackageComponentIdSchema } from "./component-reference";
import { firstPublicationAccessSchema } from "./object-publication";

export const DOMAIN_COMPONENT_PACKAGES_PATH = "/api/domain-component-packages";
export const DOMAIN_COMPONENT_PACKAGE_PATHS = {
  install: workbenchRoutePath(workbenchManagement.componentSave.routes.install, ""),
  resolve: DOMAIN_COMPONENT_PACKAGES_PATH + "/resolve",
  asset: DOMAIN_COMPONENT_PACKAGES_PATH + "/asset",
} as const;

// Multipart decoding supplies the binary parts and parses the optional first-publication selection.
const publication = { publicationAccess: firstPublicationAccessSchema.optional() };
export const domainPackageInstallRequestSchema = z.union([
  componentPackageInstallRequestSchema.options[0].extend(publication),
  componentPackageInstallRequestSchema.options[1].extend(publication),
]);
export type DomainPackageInstallRequest = z.infer<typeof domainPackageInstallRequestSchema>;

export const domainPackageSummarySchema = appsSdkBuildSchema.extend({
  name: componentPackageNameSchema,
  componentIds: z.array(domainPackageComponentIdSchema).min(1),
});
export type DomainPackageSummary = z.infer<typeof domainPackageSummarySchema>;

export const domainPackageResolveRequestSchema = z.object({
  componentIds: z.array(domainPackageComponentIdSchema).min(1).max(200),
}).strict();
export type DomainPackageResolveRequest = z.infer<typeof domainPackageResolveRequestSchema>;

export const domainPackageResolveResponseSchema = z.object({
  packages: z.array(resolvedDomainPackageSchema),
}).strict();
export type DomainPackageResolveResponse = z.infer<typeof domainPackageResolveResponseSchema>;

/** Asset access is always bound to a specific component of the active release. */
export const domainPackageAssetRequestSchema = z.object({
  componentId: domainPackageComponentIdSchema,
  digest: appsSdkBuildSchema.shape.digest,
  path: runtimeRelativePathSchema,
}).strict();
export type DomainPackageAssetRequest = z.infer<typeof domainPackageAssetRequestSchema>;
