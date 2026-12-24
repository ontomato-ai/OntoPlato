import type { AgentHostAgent } from "./agent-host";
import { z } from "zod";
import { applicationCategorySchema, applicationMetadataSchema } from "./application-metadata";
import { applicationEntryRootsChangedSchema } from "./entry-dependencies";
import { marketApplicationBuiltinSchema } from "./market";
import { applicationMenuEntrySchema, panelApplicationEntryUseSchema } from "./product-panels";

const names = applicationMetadataSchema.shape.names;
const sequence = z.string().regex(/^[0-9]+$/).refine((value) => BigInt(value) <= 9223372036854775807n);
const categories = applicationCategorySchema;
/**
 * Where an application sits in the rail: the platform's navigation (`top`), only through the domain's defaults or a
 * reader's favorites (`shortcuts`), the builders, ontology and operations (`apps`), or settings above the account
 * (`bottom`). The ontology service's catalog reports it: only the platform's own applications have a fixed place, and
 * every other application is a `shortcuts` one.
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
  allowSharing: z.boolean().optional(),
  market: marketApplicationBuiltinSchema.optional(),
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
  allowSharing: z.boolean().optional(),
}));
export type CatalogApplication = z.infer<typeof applicationCatalogSchema>[number];
export const navigationApplicationCatalogSchema = z.array(applicationCatalogSchema.element.required({ entryPaths: true, ownerService: true }));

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

/** Whether an application is opened at its platform entry (`applicationRootPath`): panel applications and connected ones. */
export function opensAtApplicationRoot(app: Pick<CatalogApplication, "kind" | "entry">): boolean {
  return app.kind === "connected" || isPanelApplication(app);
}

/**
 * The address that opens an application, wherever a page leads to it: an external application's launcher, the platform
 * entry of one opened there, or the application's declared home.
 */
export function applicationOpenAddress(app: Pick<CatalogApplication, "id" | "kind" | "entry">): string {
  if (app.entry.path.startsWith("/__external/") || app.kind === "link") return app.entry.path;
  if (opensAtApplicationRoot(app)) return applicationRootPath(app.id);
  return app.entry.home ?? app.entry.path;
}

/**
 * The address that opens an agent, wherever a page leads to it: the agent platform's conversation with that agent,
 * or the application the agent belongs to. Agents without a resolvable application (system-level agents) keep their
 * own conversation.
 */
export function agentOpenAddress(
  agent: Pick<AgentHostAgent, "id" | "applicationId">,
  application: Pick<CatalogApplication, "id" | "kind" | "entry"> | null | undefined,
): string {
  const agentChat = `/agents/chat?agentId=${encodeURIComponent(agent.id)}`;
  if (agent.applicationId === "agents") return agentChat;
  return application ? applicationOpenAddress(application) : agentChat;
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

export const memberRemovedEventSchema = z.object({
  sequence,
  type: z.literal("member.removed"),
  domainId: z.string().min(1),
  userId: z.string().min(1),
  membershipId: z.string().min(1),
  membershipSeq: z.number().int().positive().optional(),
  occurredAt: z.string().datetime(),
});
export type MemberRemovedEvent = z.infer<typeof memberRemovedEventSchema>;

export const platformEventSchema = z.discriminatedUnion("type", [
  accountDeletedEventSchema,
  domainDeletedEventSchema,
  memberRemovedEventSchema,
  applicationEntryRootsChangedSchema,
]);
export type PlatformEvent = z.infer<typeof platformEventSchema>;

export const platformEventPageSchema = z.object({
  events: z.array(platformEventSchema),
  nextCursor: sequence,
  hasMore: z.boolean(),
});
export type PlatformEventPage = z.infer<typeof platformEventPageSchema>;
