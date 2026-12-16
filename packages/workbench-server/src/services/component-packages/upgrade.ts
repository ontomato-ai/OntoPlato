import { isDeepStrictEqual } from "node:util";
import { packageComponentId } from "@ontomato/contracts/component-reference";
import { transaction } from "../../infrastructure/postgres-transaction";
import { usableCurrentIds } from "../product-panels/access";
import { productReferenceKey } from "../product-panels/references";
import { declarationChanges, directDeclarationChanges, findComponentUsers, type DeclarationChange } from "../product-panels/component-users";
import type { CheckComponentPackageUpgrade, ComponentPackageUpgradeChange } from "./store";

type ResourceRef = ComponentPackageUpgradeChange["projections"][number];
type Change = DeclarationChange & {
  component: string;
  projections: Map<string, ResourceRef>;
  panels: Map<string, ResourceRef>;
};

export const checkComponentPackageUpgrade: CheckComponentPackageUpgrade = async (previous, candidate, caller) => {
  const scope = caller.diagnosticsScope === "domain" ? "domain" : "platform";
  const next = new Map(candidate?.components.map(item => [packageComponentId(scope, item.componentId), item] as const));
  const old = new Map(previous.components.map(item => [packageComponentId(scope, item.componentId), item] as const)
    .filter(([id, item]) => !isDeepStrictEqual(item, next.get(id))));
  if (!old.size) return [];

  const found = new Map<string, Change>();
  function changeFor(component: string, change: DeclarationChange): Change {
    const key = JSON.stringify([component, change.field, change.before, change.after]);
    const item = found.get(key) ?? { ...change, component, projections: new Map(), panels: new Map() };
    found.set(key, item);
    return item;
  }
  const { rows, users, directPanels } = await transaction(async client => {
    await client.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY");
    return findComponentUsers([...old.keys()], client, scope === "domain" ? caller.domainId : undefined);
  });
  for (const row of rows) {
    const projection = { id: row.id, domainId: row.domainId };
    const projectionKey = productReferenceKey(projection);
    const panels = [...(users.get(projectionKey)?.values() ?? [])];
    for (const change of declarationChanges(row.definition, old.get(row.component)!, next.get(row.component), panels)) {
      const entry = changeFor(row.component, change);
      entry.projections.set(projectionKey, projection);
      for (const { id, domainId } of panels) entry.panels.set(productReferenceKey({ id, domainId }), { id, domainId });
    }
  }
  for (const panel of directPanels) {
    const { component, id, domainId } = panel;
    for (const change of directDeclarationChanges(panel, old.get(component)!, next.get(component))) {
      const entry = changeFor(component, change);
      entry.panels.set(productReferenceKey({ id, domainId }), { id, domainId });
    }
  }
  if (!found.size) return [];

  const deployment = caller.diagnosticsScope === "deployment";
  const inScope = ({ domainId }: ResourceRef) => domainId === null || domainId === caller.domainId;
  const ids = (entries: ResourceRef[]) => [...new Set(entries.map(({ id }) => id))].sort();
  async function visibleIds(kind: "panel" | "projection", field: "panels" | "projections") {
    if (deployment || !caller.domainId) return new Set<string>();
    const refs = [...found.values()].flatMap(change => [...change[field].values()].filter(inScope));
    return refs.length ? usableCurrentIds(kind, caller.domainId, [...new Set(refs.map(ref => ref.id))], caller.credentials) : new Set<string>();
  }
  const [visiblePanels, visibleProjections] = await Promise.all([
    visibleIds("panel", "panels"), visibleIds("projection", "projections"),
  ]);
  function visible(entries: Map<string, ResourceRef>, allowed: Set<string>) {
    return [...entries.values()].filter(ref => deployment || (inScope(ref) && allowed.has(ref.id)))
      .sort((a, b) => (a.domainId ?? "").localeCompare(b.domainId ?? "") || a.id.localeCompare(b.id));
  }
  return [...found.values()].map(({ projections, panels, ...change }) => {
    const affectedProjections = visible(projections, visibleProjections);
    const affectedPanels = visible(panels, visiblePanels);
    const hiddenPanelCount = panels.size - affectedPanels.length;
    const hiddenProjectionCount = projections.size - affectedProjections.length;
    return {
      ...change, projections: affectedProjections, panels: affectedPanels,
      projectionIds: ids(affectedProjections), panelIds: ids(affectedPanels),
      ...(scope === "domain" && hiddenPanelCount && { hiddenPanelCount }),
      ...(scope === "domain" && hiddenProjectionCount && { hiddenProjectionCount }),
    };
  }).sort((a, b) => a.component.localeCompare(b.component) || a.field.localeCompare(b.field));
};
