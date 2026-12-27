import { z } from "zod";
import { applicationCategorySchema, applicationMetadataSchema } from "./application-metadata";
import { panelFormRequestSchema } from "./panel-read-values";
import { applicationFormSectionSchema } from "./product-catalog-query";
import { productCurrentIdParamsSchema } from "./product-record-id";
import {
  applicationCatalogueEntriesSchema, applicationPanelUseSchema, applicationPanelUsesManagementSchema,
  frameConversationEntrySchema,
} from "./product-catalogue-values";
import { applicationDeliverySchema, panelApplicationEntrySchema, registerApplicationPanelUsesRequestSchema } from "./product-panels";

export { applicationCatalogueEntriesSchema } from "./product-catalogue-values";

const domainWideEntrySchema = z.object({
  id: z.string(),
  label: z.string(),
  open: z.boolean(),
}).strict();

const domainWideSummarySchema = z.object({
  state: z.enum(["all", "partial", "none"]),
  openCount: z.number().int().nonnegative(),
  totalCount: z.number().int().nonnegative(),
  entries: z.array(domainWideEntrySchema),
}).strict();

const summary = applicationMetadataSchema.pick({ names: true, descriptions: true, icon: true }).extend({
  id: productCurrentIdParamsSchema.shape.id,
  source: z.enum(["builtin", "domain"]),
  canMaintain: z.boolean(),
  managed: z.boolean().optional(),
  myPermissionLabel: z.string().optional(),
  canEditEntries: z.boolean(),
  canCopy: z.boolean(),
  entryCount: z.number().int().nonnegative(),
  allowStandalone: z.boolean(),
  allowSharing: z.boolean().optional(),
  category: applicationCategorySchema.optional(),
  updatedAt: z.string().optional(),
  ownerName: z.string().optional(),
  domainWide: domainWideSummarySchema.optional(),
});

export const applicationCatalogueQueryResultSchema = z.object({
  rows: z.array(summary),
  total: z.number().int().nonnegative().optional(),
  nextCursor: z.string().optional(),
}).strict();

export const applicationEntryAdmissionSchema = z.object({
  state: z.enum(["domain", "policy", "none"]),
  label: z.string(),
  domainWide: z.boolean(),
  policyNames: z.array(z.string()),
}).strict();

export const applicationCatalogueRecordSchema = summary
  .merge(applicationCatalogueEntriesSchema.pick({ entry: true, panelUses: true }))
  .merge(applicationPanelUsesManagementSchema.pick({
    framePanelId: true, theme: true, delivery: true,
  }).partial())
  .extend(applicationMetadataSchema.shape)
  .extend({
    managedReason: z.string().min(1).optional(),
    canReadPolicies: z.boolean().optional(),
    domainPolicyId: z.string().min(1).optional(),
  })
  .strict();

export const applicationCatalogueFormRequestSchema = panelFormRequestSchema.extend({
  section: applicationFormSectionSchema,
  entryId: z.string().min(1).optional(),
});
export type ApplicationCatalogueFormRequest = z.infer<typeof applicationCatalogueFormRequestSchema>;

export const applicationIdentityUpdateSchema = applicationMetadataSchema.pick({ names: true, descriptions: true, icon: true }).extend({
  allowStandalone: z.boolean().optional(),
  allowSharing: z.boolean().optional(),
});
export const applicationCatalogueCreateSchema = registerApplicationPanelUsesRequestSchema.required({
  declaration: true, initialOpenEntryIds: true,
});
export const applicationEntriesUpdateSchema = registerApplicationPanelUsesRequestSchema.omit({
  declaration: true, initialOpenEntryIds: true, allowStandalone: true, allowSharing: true, category: true,
});

const sourcePath = z.string().regex(/^\/(?!\/)/);
const sourceEntryBase = registerApplicationPanelUsesRequestSchema.shape.entry.extend({
  path: sourcePath,
});
const sourceEntry = sourceEntryBase.passthrough().superRefine((entry, ctx) => {
  for (const key of Object.keys(entry)) {
    if (key === "path" || key === "renderer") continue;
    if (key === "home") {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["home"],
        message: "entry.home is derived by the platform from admitted entries and must not be written in application.json",
      });
    } else {
      ctx.addIssue({ code: z.ZodIssueCode.unrecognized_keys, keys: [key] });
    }
  }
}) as unknown as typeof sourceEntryBase;

export const applicationSourceManifestSchema = registerApplicationPanelUsesRequestSchema.omit({ allowSharing: true }).extend({
  declaration: applicationMetadataSchema,
  entry: sourceEntry,
});
export type ApplicationSourceManifest = z.infer<typeof applicationSourceManifestSchema>;

const idMapSchema = z.record(z.string().min(1), z.string().min(1));

const relocationEntryUseSchema = z.union([applicationPanelUseSchema, frameConversationEntrySchema]);

export const relocateApplicationSourceRequestSchema = z.object({
  entry: sourceEntryBase,
  panelUses: z.array(relocationEntryUseSchema),
  framePanelId: productCurrentIdParamsSchema.shape.id.optional(),
  delivery: applicationDeliverySchema.optional(),
  ownedPanelIds: z.array(productCurrentIdParamsSchema.shape.id),
  ownedProjectionIds: z.array(productCurrentIdParamsSchema.shape.id),
}).strict();
export type RelocateApplicationSourceRequest = z.infer<typeof relocateApplicationSourceRequestSchema>;

export const relocateApplicationSourceResultSchema = z.object({
  entry: panelApplicationEntrySchema,
  panelUses: z.array(relocationEntryUseSchema),
  initialOpenEntryIds: z.array(z.string()),
  framePanelId: productCurrentIdParamsSchema.shape.id.nullable().optional(),
  delivery: applicationDeliverySchema.nullable().optional(),
  panelIdMap: idMapSchema,
  projectionIdMap: idMapSchema,
  pathMap: idMapSchema,
  pageKeyMap: idMapSchema,
}).strict();
export type ApplicationRelocationPlan = z.infer<typeof relocateApplicationSourceResultSchema>;
