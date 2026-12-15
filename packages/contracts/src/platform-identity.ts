import { z } from "zod";
import { applicationMetadataSchema } from "./application-metadata";
import { applicationEntryRootsChangedSchema } from "./entry-dependencies";
import { applicationMenuEntrySchema, panelApplicationEntryUseSchema } from "./product-panels";

const names = applicationMetadataSchema.shape.names;
const sequence = z.string().regex(/^[0-9]+$/).refine((value) => BigInt(value) <= 9223372036854775807n);
const categories = z.enum(["business", "build", "admin"]);
/**
 * Where a platform application sits in the rail: the platform's navigation (`top`), only through the domain's defaults
 * or a reader's favorites (`shortcuts`), the builders, ontology and operations (`apps`), or settings above the account
 * (`bottom`).
 */
export const applicationRailSchema = z.enum(["top", "shortcuts", "builders", "apps", "bottom"]);
export type ApplicationRail = z.infer<typeof applicationRailSchema>;

export const applicationDeclarationSchema = applicationMetadataSchema.extend({
  panelUses: z.array(panelApplicationEntryUseSchema).optional(),
}).strict();
export type ApplicationDeclaration = z.infer<typeof applicationDeclarationSchema>;
export const builtinApplicationDeclarationSchema = applicationMetadataSchema.extend({
  panelUses: z.array(applicationMenuEntrySchema).optional(),
}).strict();
export const builtinApplicationSchema = z.object({
  id: z.string().regex(/^[a-z][a-z0-9-]{0,63}$/), kind: z.enum(["native", "link"]),
  rail: applicationRailSchema, category: categories, sort: z.number().int(),
  entry: z.object({ path: z.string(), renderer: z.string(), entryKey: z.string().min(1).optional(), home: z.string().optional() }),
  scheduleAdapter: z.string().nullable(), declaration: builtinApplicationDeclarationSchema,
  framePanelId: z.string().min(1).optional(),
  allowStandalone: z.boolean().optional(),
});
export type BuiltinApplication = z.infer<typeof builtinApplicationSchema>;
export const applicationCatalogSchema = z.array(z.object({
  id: z.string(), kind: z.enum(["native", "hosted", "connected", "link",'product']), names,
  ownerService: z.string().min(1).optional(),
  descriptions: z.record(z.string()), icon: z.string(), rail: applicationRailSchema, category: categories, sort: z.number(),
  entry: z.object({ path: z.string(), renderer: z.string().optional(), entryKey: z.string().min(1).optional(), home: z.string().optional() }),
  scheduleAdapter: z.string().nullable(), releaseId: z.string().nullable(),
  entryPaths: z.array(z.string().min(1)).optional(),
  singleEntry: z.boolean().optional(),
  groups: applicationMetadataSchema.shape.groups.optional(),
  panelUses: z.array(applicationMenuEntrySchema).optional(),
  framePanelId: z.string().min(1).optional(),
  allowStandalone: z.boolean().optional(),
}));
export type CatalogApplication = z.infer<typeof applicationCatalogSchema>[number];
export const navigationApplicationCatalogSchema = z.array(applicationCatalogSchema.element.required({ entryPaths: true, ownerService: true }));

/**
 * The rail position of a catalog application. Only the platform's own applications have a fixed place, the one their
 * declaration gives; every other application (published, connected or linked) reaches the rail only through the
 * domain's defaults or a reader's favorites.
 */
export function railPlacement(app: Pick<CatalogApplication, "kind" | "rail">): ApplicationRail {
  return app.kind === "native" ? app.rail : "shortcuts";
}

/** Whether an application permits opening in standalone mode (`standalone=1`); defaults to enabled when omitted. */
export function allowsStandalone(app: { allowStandalone?: boolean } | null | undefined): boolean {
  return app?.allowStandalone !== false;
}

/** The platform entry, which resolves a panel application to its first available use. */
export function applicationRootPath(applicationId: string): string {
  return `/applications/${encodeURIComponent(applicationId)}`;
}

export function isPanelApplication(app: Pick<CatalogApplication, "entry">): boolean {
  return app.entry.renderer === "panels";
}

export function isPlatformCatalogApplication(app: Pick<CatalogApplication, "kind" | "entry">): boolean {
  return app.kind !== "hosted" && (app.kind !== "product" || isPanelApplication(app));
}

export const accountDeletedEventSchema = z.object({
  sequence,
  type: z.literal("account.deleted"),
  userId: z.string().min(1),
  occurredAt: z.string().datetime(),
});
export type AccountDeletedEvent = z.infer<typeof accountDeletedEventSchema>;

export const domainDeletedEventSchema = z.object({
  sequence,
  type: z.literal("domain.deleted"),
  domainId: z.string().min(1),
  domainName: z.string(),
  actorId: z.string().min(1),
  actorLoginCode: z.string().nullable().optional(),
  occurredAt: z.string().datetime(),
});
export type DomainDeletedEvent = z.infer<typeof domainDeletedEventSchema>;

export const platformEventSchema = z.discriminatedUnion("type", [
  accountDeletedEventSchema,
  domainDeletedEventSchema,
  applicationEntryRootsChangedSchema,
]);
export type PlatformEvent = z.infer<typeof platformEventSchema>;

export const platformEventPageSchema = z.object({
  events: z.array(platformEventSchema),
  nextCursor: sequence,
  hasMore: z.boolean(),
});
export type PlatformEventPage = z.infer<typeof platformEventPageSchema>;
