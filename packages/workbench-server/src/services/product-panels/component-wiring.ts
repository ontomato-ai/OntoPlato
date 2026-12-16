import { appsSdkComponentDatum } from "@ontomato/contracts/apps-sdk";
import type { ComponentDeclaration } from "@ontomato/contracts/component-declaration";
import { parseComponentReference } from "@ontomato/contracts/component-reference";
import { panelReadResultIdSchema } from "@ontomato/contracts/panel-operations";
import { directReadDeclaration, type DirectProjectionPorts } from "@ontomato/contracts/panel-projection";
import { PANEL_RESULT_FROM_BINDING, panelComponentAcceptsResult } from "@ontomato/contracts/panel-read-results";
import { retiredProductReadResultGuidance } from "@ontomato/contracts/product-panels";
import { contributedPanelReadResultShapes } from "./read-result-shape-catalogue";

const issueCodes = {
  notProjectable: "PANEL_COMPONENT_NOT_PROJECTABLE",
  dataRequired: "PANEL_COMPONENT_DATA_REQUIRED",
  dataUnknown: "PANEL_COMPONENT_DATA_UNKNOWN",
  dataResultUndeclared: "PANEL_READ_RESULT_UNDECLARED",
  dataResultMismatch: "PANEL_COMPONENT_DATA_RESULT_MISMATCH",
  directSlotDataForbidden: "PANEL_COMPONENT_UNAVAILABLE",
  directSlotSdkForbidden: "PANEL_COMPONENT_UNAVAILABLE",
} as const;

export interface ComponentWiringIssue {
  reason: keyof typeof issueCodes;
  code: string;
  detail: string;
  field?: string;
}

function issue(reason: ComponentWiringIssue["reason"], detail: string, field?: string): ComponentWiringIssue {
  return { reason, code: issueCodes[reason], detail, field };
}

export function componentResultReferenceIssue(
  componentId: string, data: NonNullable<ComponentDeclaration["data"]>,
): ComponentWiringIssue | null {
  for (const [datum, declaration] of Object.entries(data)) {
    if (declaration.results === PANEL_RESULT_FROM_BINDING) continue;
    for (const result of declaration.results) {
      const field = `data.${datum}.results`;
      const replacement = contributedPanelReadResultShapes.find(shape => shape.replaces?.includes(result));
      const correction = retiredProductReadResultGuidance[result as keyof typeof retiredProductReadResultGuidance]
        ?? (replacement && `'${result}' has been retired; use '${replacement.id}' and register the component again`);
      if (correction) return issue("dataResultUndeclared", `Component '${componentId}', ${field} entry '${result}' is invalid: ${correction}`, field);
      if (!contributedPanelReadResultShapes.some(shape => shape.id === result))
        return issue("dataResultUndeclared", `Component '${componentId}', ${field} references undeclared result '${result}'`, field);
    }
  }
  return null;
}

/** Registration, rendering and import compare against the same effective declaration. */
export function checkProjectionComponentCompatibility(
  projection: DirectProjectionPorts, component: ComponentDeclaration,
): ComponentWiringIssue | null {
  const { data } = component;
  if (data === undefined)
    return issue("notProjectable", `componentId '${projection.componentId}' does not declare projection data`);
  for (const [name, declaration] of Object.entries(data)) {
    if (declaration.required && !Object.hasOwn(projection.data, name))
      return issue("dataRequired", `field 'data.${name}' is required by component '${projection.componentId}'`, `data.${name}`);
  }
  const invalid = componentResultReferenceIssue(projection.componentId, data);
  if (invalid) return invalid;
  for (const [name, read] of Object.entries(projection.data)) {
    const field = `data.${name}`;
    const declaration = appsSdkComponentDatum(data, name);
    if (!declaration)
      return issue("dataUnknown", `field '${field}' is not declared by component '${projection.componentId}'`, field);
    const result = directReadDeclaration(projection, read)?.result;
    if (!result || !panelReadResultIdSchema.safeParse(result).success)
      return issue("dataResultUndeclared", `field '${field}' has no declared result schema`, field);
    if (!panelComponentAcceptsResult(declaration.results, result)) {
      const accepted = declaration.results === PANEL_RESULT_FROM_BINDING ? "the actual binding result" : declaration.results.join(", ");
      return issue("dataResultMismatch", `field '${field}' returns '${result}'; component '${projection.componentId}' accepts ${accepted}`, field);
    }
  }
  return null;
}

export function checkDirectSlotComponentCompatibility(
  componentId: string, component: ComponentDeclaration,
): ComponentWiringIssue | null {
  if (parseComponentReference(componentId).source === "sdk")
    return issue("directSlotSdkForbidden", `SDK component '${componentId}' cannot be declared in manifest.components`);
  if (Object.keys(component.data ?? {}).length)
    return issue("directSlotDataForbidden", `Component '${componentId}' declares projection data and must be placed via a projection`, "data");
  return null;
}
