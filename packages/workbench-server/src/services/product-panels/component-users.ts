import { checkDirectSlotComponentCompatibility } from "./component-wiring";
import { templateComponentBindings, templateUsesPort } from "@ontomato/contracts/panel-module";
import { isDeepStrictEqual } from "node:util";
import { z } from "zod";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { appsSdkComponentDatum } from "@ontomato/contracts/apps-sdk";
import type { ComponentDeclaration } from "@ontomato/contracts/component-declaration";
import type { DirectProjectionPorts } from "@ontomato/contracts/panel-projection";
import type { PoolClient } from "pg";
import { listBuiltinProducts } from "../../infrastructure/builtin-product-registry";
import { listStoredProducts } from "../../infrastructure/product-storage-client";
import { findProjectionPanelUsers } from "./references";

export type DeclarationChange = { field: string; before?: RuntimeJsonValue; after?: RuntimeJsonValue };
const storedUses = z.object({
  data: z.record(z.unknown()).catch({}),
  config: z.record(z.unknown()).catch({}),
  inputs: z.record(z.unknown()).catch({}),
  outputs: z.record(z.unknown()).catch({}),
  operations: z.record(z.unknown()).catch({}),
}).catch({ data: {}, config: {}, inputs: {}, outputs: {}, operations: {} });
const boundOperation = z.object({ operation: z.object({ id: z.string() }) });

function portType(port: DirectProjectionPorts["inputs"][string] | undefined): RuntimeJsonValue | undefined {
  if (port?.kind !== "object-union") return port;
  return "layers" in port ? { ...port, layers: [...new Set(port.layers)].sort() }
    : { ...port, objectTypes: [...new Set(port.objectTypes)].sort() };
}

export function declarationChanges(
  definition: unknown, component: ComponentDeclaration, next: ComponentDeclaration | undefined,
  panels: Iterable<{ inputs: ReadonlySet<string>; outputs: ReadonlySet<string> }>,
): DeclarationChange[] {
  if (!next) return [{ field: "component", before: component.componentId }];
  const uses = storedUses.parse(definition);
  const changes: DeclarationChange[] = [];
  const compare = (field: string, before?: RuntimeJsonValue, after?: RuntimeJsonValue) => {
    if (!isDeepStrictEqual(before, after)) changes.push({ field, before, after });
  };
  const dataType = (datum: ReturnType<typeof appsSdkComponentDatum>) => datum && ({
    results: [...new Set(datum.results)].sort(),
    runtimeParams: [...new Set(datum.runtimeParams ?? [])].sort(),
  });
  for (const name of Object.keys(uses.data)) {
    const before = appsSdkComponentDatum(component.data, name);
    if (before) compare(`data.${name}`, dataType(before), dataType(appsSdkComponentDatum(next.data, name)));
  }
  for (const [name, datum] of Object.entries(next.data ?? {})) {
    if (datum.required && !appsSdkComponentDatum(component.data, name)?.required && !Object.hasOwn(uses.data, name))
      compare(`data.${name}`, undefined, { ...dataType(datum), required: true });
  }
  for (const field of component.config ?? []) {
    if (Object.hasOwn(uses.config, field.name))
      compare(`config.${field.name}`, field.type, next.config?.find(item => item.name === field.name)?.type);
  }
  for (const field of next.config ?? []) {
    const before = component.config?.find(item => item.name === field.name);
    if (field.required && field.default === undefined && !Object.hasOwn(uses.config, field.name) &&
        (!before?.required || before.default !== undefined))
      compare(`config.${field.name}`, before && { type: before.type, required: before.required }, { type: field.type, required: true });
  }
  const connections = [...panels];
  for (const side of ["inputs", "outputs"] as const) {
    const names = new Set([...Object.keys(uses[side]), ...connections.flatMap(panel => [...panel[side]])]);
    for (const name of names) {
      const before = component[side]?.[name];
      if (before) compare(`${side}.${name}`, portType(before), portType(next[side]?.[name]));
    }
  }
  const handlers = new Set(Object.values(uses.operations).flatMap(value => {
    const parsed = boundOperation.safeParse(value);
    return parsed.success ? [parsed.data.operation.id] : [];
  }));
  for (const { name, handlerRef } of component.operations ?? []) {
    if (Object.hasOwn(uses.operations, name) || handlers.has(handlerRef))
      compare(`operations.${name}`, handlerRef, next.operations?.find(operation => operation.name === name)?.handlerRef);
  }
  // An empty declaration can still bear an ordinary projection. Omission makes the component unprojectable.
  if (component.data !== undefined && next.data === undefined && !changes.some(change => change.field.startsWith("data.")))
    compare("data", {}, undefined);
  return changes;
}

type DirectPanelUse = {
  domainId: string | null;
  id: string;
  component: string;
  bindings: ReturnType<typeof templateComponentBindings>;
};

export function directDeclarationChanges(
  use: DirectPanelUse, previous: ComponentDeclaration, next: ComponentDeclaration | undefined,
): DeclarationChange[] {
  if (!next) return [{ field: "component", before: previous.componentId }];
  if (checkDirectSlotComponentCompatibility(use.component, next)) return [{ field: "data", after: "projection" }];
  const changes: DeclarationChange[] = [];
  for (const kind of ["props", "events", "slots"] as const) {
    for (const port of previous.ports[kind]) {
      if (!use.bindings.some(binding => templateUsesPort(binding[kind], port.name))) continue;
      const after = next.ports[kind].find(item => item.name === port.name)?.type;
      if (after !== port.type) changes.push({ field: `ports.${kind}.${port.name}`, before: port.type, after });
    }
  }
  for (const prop of next.ports.props) {
    if (!prop.required || prop.default !== undefined) continue;
    const before = previous.ports.props.find(item => item.name === prop.name);
    if (before?.required && before.default === undefined) continue;
    if (use.bindings.some(binding => !templateUsesPort(binding.props, prop.name)))
      changes.push({ field: `ports.props.${prop.name}`, after: { type: prop.type, required: true } });
  }
  return changes;
}

function compareScopedId(left: { domainId: string | null; id: string }, right: { domainId: string | null; id: string }): number {
  return (left.domainId ?? "").localeCompare(right.domainId ?? "") || left.id.localeCompare(right.id);
}

/** Deployed components can have users in any domain. Domain components have users only in their owning domain. */
export async function findComponentUsers(componentIds: readonly string[], client: Pick<PoolClient, "query">, domainId?: string) {
  const uniqueComponentIds = [...new Set(componentIds)];
  if (!uniqueComponentIds.length) {
    return {
      rows: [] as Array<{ domainId: string | null; id: string; component: string; definition: unknown }>,
      users: new Map() as Awaited<ReturnType<typeof findProjectionPanelUsers>>,
      directPanels: [] as DirectPanelUse[],
    };
  }
  const targetSet = new Set(uniqueComponentIds);
  const allDomains = domainId === undefined;

  const [storedProjections, storedDirectPanels] = await Promise.all([
    listStoredProducts({
      domainId: allDomains ? null : domainId,
      allDomains,
      kind: "PROJECTION",
      targetFilter: { targetKind: "COMPONENT", targetIds: uniqueComponentIds, usage: "projection.component" },
      includeDefinition: true,
    }),
    listStoredProducts({
      domainId: allDomains ? null : domainId,
      allDomains,
      kind: "PANEL",
      targetFilter: { targetKind: "COMPONENT", targetIds: uniqueComponentIds, usage: "member.component" },
      includeDefinition: true,
    }),
  ]);

  const rows: Array<{ domainId: string | null; id: string; component: string; definition: unknown }> = [];
  for (const item of storedProjections.items) {
    const def = item.definition ?? {};
    const component = typeof def.componentId === "string" ? def.componentId : "";
    if (!targetSet.has(component)) continue;
    rows.push({ domainId: item.domainId, id: item.id, component, definition: def });
  }
  if (allDomains) {
    for (const builtin of listBuiltinProducts("projection")) {
      const component = typeof builtin.definition.componentId === "string" ? builtin.definition.componentId : "";
      if (!targetSet.has(component)) continue;
      rows.push({ domainId: null, id: builtin.id, component, definition: builtin.definition });
    }
  }
  rows.sort(compareScopedId);

  const directPanels: DirectPanelUse[] = [];
  function collectDirect(id: string, domainId: string | null, definition: Record<string, unknown>) {
    const { manifest, content } = definition as { manifest: { components?: Record<string, string> }; content: { html: string } };
    if (!manifest.components) return;
    const components = [...new Set(Object.values(manifest.components))].filter(item => targetSet.has(item));
    if (!components.length) return;
    const uses = templateComponentBindings(content.html, manifest.components);
    for (const component of components)
      directPanels.push({ id, domainId, component, bindings: uses.filter(use => use.componentId === component) });
  }
  for (const item of storedDirectPanels.items) collectDirect(item.id, item.domainId, item.definition!);
  if (allDomains) {
    for (const builtin of listBuiltinProducts("panel")) collectDirect(builtin.id, null, builtin.definition);
  }
  directPanels.sort(compareScopedId);

  const users: Awaited<ReturnType<typeof findProjectionPanelUsers>> = rows.length ? await findProjectionPanelUsers(rows, client) : new Map();
  return { rows, users, directPanels };
}
