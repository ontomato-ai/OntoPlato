import { pageComposerAgentTargetSchema } from "@ontomato/contracts/panel-conversation-entry";
import type { builtinProductProjectionInputSchema, productProjectionInputSchema } from "@ontomato/contracts/product-panels";

type Projection = ReturnType<typeof productProjectionInputSchema.parse> | ReturnType<typeof builtinProductProjectionInputSchema.parse>;

export function* declaredProjectionAgents(projection: Projection) {
  const target = projection.conversationEntry?.target;
  if (target && target.kind !== "page-default") yield { target, field: "conversationEntry.target" };

  if (projection.componentId !== "@ontomato/sdk:ObjectList" && projection.componentId !== "@ontomato/sdk:GroupedGrid") return;
  const rowActions = projection.config.rowActions;
  if (!rowActions || typeof rowActions !== "object" || Array.isArray(rowActions) || !Array.isArray(rowActions.items)) return;
  for (const [index, item] of rowActions.items.entries()) {
    if (!item || typeof item !== "object" || Array.isArray(item) || item.kind !== "conversation" || item.target === undefined) continue;
    const agent = pageComposerAgentTargetSchema.parse(item.target, { path: ["config", "rowActions", "items", index, "target"] });
    if (agent.kind !== "page-default") yield { target: agent, field: `config.rowActions.items.${index}.target` };
  }
}
