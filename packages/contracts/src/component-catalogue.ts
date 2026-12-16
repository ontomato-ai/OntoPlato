import { z } from "zod";
import { appsSdkComponentCatalogEntrySchema } from "./apps-sdk";
import { componentPackageComponentSchema } from "./component-packages";
import { componentReferenceIdSchema, componentPackageRefSchema, parseComponentReference } from "./component-reference";
import { domainComponentInputSchema } from "./domain-components";

export const COMPONENT_CATALOGUE_PATH = "/api/component-catalogue";

export const componentCatalogueQuerySchema = z.object({
  search: z.string().optional(),
  offset: z.coerce.number().int().nonnegative().default(0),
  limit: z.coerce.number().int().min(1).max(200).default(100),
}).strict();

const entry = z.object({ componentId: componentReferenceIdSchema, label: z.string().min(1) }).strict();
const packaged = entry.extend({
  packageRef: componentPackageRefSchema,
  declaration: componentPackageComponentSchema,
});

export const componentCatalogueEntrySchema = z.discriminatedUnion("source", [
  entry.extend({ source: z.literal("sdk"), declaration: appsSdkComponentCatalogEntrySchema }),
  entry.extend({ source: z.literal("domain-component"), declaration: domainComponentInputSchema.shape.declaration }),
  packaged.extend({ source: z.literal("platform-package") }),
  packaged.extend({ source: z.literal("domain-package") }),
]).superRefine((item, ctx) => {
  const ref = parseComponentReference(item.componentId);
  const localId = ref.source === "sdk" ? ref.memberName
    : ref.source === "domain-component" ? ref.componentId : ref.declarationId;
  if (item.source !== ref.source || item.declaration.componentId !== localId
      || ("packageRef" in item && (!("packageRef" in ref) || item.packageRef !== ref.packageRef))) {
    ctx.addIssue({ code: "custom", path: ["componentId"], message: "The reference must identify the selected component" });
  }
});
export type ComponentCatalogueEntry = z.infer<typeof componentCatalogueEntrySchema>;

export const componentCatalogueResponseSchema = z.object({
  items: z.array(componentCatalogueEntrySchema),
  total: z.number().int().nonnegative(),
}).strict();
export type ComponentCatalogueResponse = z.infer<typeof componentCatalogueResponseSchema>;
