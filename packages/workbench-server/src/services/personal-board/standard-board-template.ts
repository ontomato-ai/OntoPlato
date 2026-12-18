import { createHash } from "node:crypto";
import { z } from "zod";
import { personalBoardGroupSchema } from "@ontomato/contracts/platform-home";
import { domainProductIdSchema } from "@ontomato/contracts/product-record-id";
import { productPanelInputSchema, productProjectionInputSchema, type ProductPanelInput, type ProductProjectionInput } from "@ontomato/contracts/product-panels";
import { canonicalJsonString } from "../app-builder/source-codec";

const boardItems = z.array(z.object({
  id: z.string().regex(/^item_[a-f0-9]+$/u),
  projectionId: domainProductIdSchema,
  groupId: personalBoardGroupSchema.shape.id,
  title: z.string(),
  colSpan: z.number().int().positive(),
  rowSpan: z.number().int().positive(),
}).strict());
const gridLayout = z.object({ groups: z.array(personalBoardGroupSchema).min(1), items: boardItems }).strict().superRefine(({ groups, items }, ctx) => {
  const groupIds = new Set(groups.map(group => group.id));
  if (groupIds.size !== groups.length || new Set(items.map(item => item.id)).size !== items.length
    || items.some(item => !groupIds.has(item.groupId)))
    ctx.addIssue({ code: "custom", message: "Board item and group IDs must be distinct and linked" });
});
const gridConfig = z.object({
  ...gridLayout.innerType().shape,
  boardSchemaVersion: z.literal(1),
  boardStructureDigest: z.string(),
}).strict();

export type BoardLayout = z.infer<typeof gridLayout>;
export const GRID_COMPONENT = "@ontomato/sdk:GroupedGrid";

export function standardBoardTemplate(name: string, gridId: string, layout: BoardLayout): {
  panel: ProductPanelInput; grid: ProductProjectionInput;
} {
  const { groups, items } = gridLayout.parse(layout);
  const manifest = {
    state: {},
    members: {
      boardGrid: { target: { projectionId: gridId } },
      ...Object.fromEntries(items.map(item => [item.id, { target: { projectionId: item.projectionId } }])),
    },
  };
  const content = {
    html: [
      '<div id="app"><projection slot="boardGrid">',
      '<template #item="{ itemId }">',
      ...items.map(item => `<projection v-if="itemId === '${item.id}'" slot="${item.id}"></projection>`),
      '</template></projection></div>',
    ].join("\n"),
    module: "export default {};\n",
    messages: {},
  };
  const boardStructureDigest = createHash("sha256").update(canonicalJsonString({ manifest, content, groups, items })).digest("hex");
  return {
    panel: productPanelInputSchema.parse({ name, description: "", visibility: "private", content, manifest }),
    grid: productProjectionInputSchema.parse({
      name: "Board grid", description: "", visibility: "private", componentId: GRID_COMPONENT,
      inputs: {}, outputs: {}, data: {}, config: { groups, items, boardSchemaVersion: 1, boardStructureDigest },
    }),
  };
}

export function inspectBoardLayout(
  panel: Pick<ProductPanelInput, "name" | "manifest" | "content"> & { editable: boolean; scope: "personal" | "domain" },
  projections: ReadonlyMap<string, { revision: number; definition: ProductProjectionInput }>,
) {
  const target = panel.manifest.members.boardGrid?.target;
  if (!panel.editable || panel.scope !== "personal" || !target || !("projectionId" in target))
    return { layoutKind: "custom" as const };
  const grid = projections.get(target.projectionId);
  if (grid?.definition.componentId !== GRID_COMPONENT) return { layoutKind: "custom" as const };
  const config = gridConfig.safeParse(grid.definition.config);
  if (!config.success) return { layoutKind: "custom" as const };
  const layout = gridLayout.safeParse({ groups: config.data.groups, items: config.data.items });
  if (!layout.success) return { layoutKind: "custom" as const };
  const canonical = standardBoardTemplate(panel.name, target.projectionId, layout.data);
  if (panel.content.html !== canonical.panel.content.html || panel.content.module !== canonical.panel.content.module
    || canonicalJsonString(panel.manifest) !== canonicalJsonString(canonical.panel.manifest)
    || config.data.boardStructureDigest !== canonical.grid.config.boardStructureDigest)
    return { layoutKind: "custom" as const };
  return { layoutKind: "standard" as const, ...layout.data, gridId: target.projectionId, gridRevision: grid.revision };
}
