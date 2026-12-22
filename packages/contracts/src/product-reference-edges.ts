import { z } from "zod";
import {
  ACTION,
  AGENT_DEFINITION,
  DASHBOARD_CARD,
  FUNCTION,
  METRIC_VIEW,
} from "./platform-object-identifiers";
import { platformObjectTypes, platformOperationOwners } from "./platform-object-types";
import { builtinProductIdSchema } from "./product-record-id";
import { builtinProductPanelInputSchema, builtinProductProjectionInputSchema } from "./product-panels";

/** Unified kinds stored in Java `governed_product_object.kind` (Phase 1 active + Phase 2 reserved). */
export const GOVERNED_PRODUCT_KINDS = [
  "PANEL",
  "PROJECTION",
  "COMPONENT",
  "OBJECT_DETAIL",
  "AGENT",
  "SKILL",
] as const;

export const governedProductKindSchema = z.enum(GOVERNED_PRODUCT_KINDS);
export type GovernedProductKind = z.infer<typeof governedProductKindSchema>;

/** Unified reference target kinds stored in Java `governed_product_reference.target_kind`. */
export const REFERENCE_TARGET_KINDS = [
  "PANEL",
  "PROJECTION",
  "COMPONENT",
  "OBJECT_TYPE",
  "INTERFACE",
  "ACTION",
  "METRIC",
  "READ_FUNCTION",
  "AGENT",
  "SKILL",
  "DASHBOARD_CARD",
] as const;

export const referenceTargetKindSchema = z.enum(REFERENCE_TARGET_KINDS);
export type ReferenceTargetKind = z.infer<typeof referenceTargetKindSchema>;

/** Unified reference usages stored in Java `governed_product_reference.usage`. */
export const REFERENCE_USAGES = [
  "member.panel",
  "member.projection",
  "member.component",
  "panel.object-detail-class",
  "projection.component",
  "projection.object-type",
  "projection.interface",
  "projection.action",
  "projection.metric",
  "projection.read-function",
  "projection.agent",
  "projection.dashboard-card",
  "object-detail.panel",
  "object-detail.object-type",
  "agent.skill",
] as const;

export const referenceUsageSchema = z.enum(REFERENCE_USAGES);
export type ReferenceUsage = z.infer<typeof referenceUsageSchema>;

export const productReferenceEdgeSchema = z.object({
  targetKind: referenceTargetKindSchema,
  targetId: z.string().min(1),
  usage: referenceUsageSchema,
}).strict();

export type ProductReferenceEdge = z.infer<typeof productReferenceEdgeSchema>;

/** Static build-time builtin catalog JSON schema shared between Node generator and Java classpath loader. */
export const builtinProductCatalogItemSchema = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("PANEL"),
    id: builtinProductIdSchema,
    name: z.string(),
    template: z.boolean(),
    references: z.array(productReferenceEdgeSchema),
    definition: builtinProductPanelInputSchema,
  }).strict(),
  z.object({
    kind: z.literal("PROJECTION"),
    id: builtinProductIdSchema,
    name: z.string(),
    references: z.array(productReferenceEdgeSchema),
    definition: builtinProductProjectionInputSchema,
  }).strict(),
  z.object({
    kind: z.literal("COMPONENT"),
    id: z.string().min(1),
    name: z.string(),
    references: z.array(productReferenceEdgeSchema),
  }).strict(),
]);

export type BuiltinProductCatalogItem = z.infer<typeof builtinProductCatalogItemSchema>;

export const builtinProductCatalogSchema = z.object({
  schemaVersion: z.literal(2),
  items: z.array(builtinProductCatalogItemSchema),
}).strict();

export type BuiltinProductCatalog = z.infer<typeof builtinProductCatalogSchema>;

function compareAscii(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

export function compareProductReferenceEdges(left: ProductReferenceEdge, right: ProductReferenceEdge): number {
  return compareAscii(left.targetKind, right.targetKind)
    || compareAscii(left.targetId, right.targetId)
    || compareAscii(left.usage, right.usage);
}

/** Deduplicate and sort reference edges deterministically by `(targetKind, targetId, usage)`. */
export function normalizeProductReferenceEdges(edges: Iterable<ProductReferenceEdge>): ProductReferenceEdge[] {
  const unique = new Map<string, ProductReferenceEdge>();
  for (const edge of edges) {
    const key = `${edge.targetKind}\0${edge.targetId}\0${edge.usage}`;
    if (!unique.has(key)) unique.set(key, edge);
  }
  return [...unique.values()].sort(compareProductReferenceEdges);
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function nonEmptyString(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

function addConcreteObjectType(target: Set<string>, value: unknown) {
  const id = nonEmptyString(value);
  if (!id || id === "@any" || id === "@binding" || id.startsWith("@data:")) return;
  target.add(id);
}

function collectPortObjectTypes(target: Set<string>, port: unknown) {
  const record = asRecord(port);
  if (!record) return;
  if (record.kind === "object") {
    addConcreteObjectType(target, record.objectType);
    return;
  }
  if (record.kind === "child-object") {
    addConcreteObjectType(target, record.parentType);
    return;
  }
  if (record.kind === "list") {
    collectPortObjectTypes(target, record.items);
    return;
  }
  if (record.kind === "object-union") {
    if (Array.isArray(record.objectTypes)) {
      for (const item of record.objectTypes) addConcreteObjectType(target, item);
    }
    if (Array.isArray(record.layers)) {
      const layers = new Set(record.layers.filter((item): item is string => typeof item === "string"));
      for (const [typeId, declaration] of Object.entries(platformObjectTypes)) {
        if (declaration.layer && layers.has(declaration.layer)) target.add(typeId);
      }
    }
  }
}

function collectAgentTarget(edges: ProductReferenceEdge[], rawTarget: unknown) {
  const target = asRecord(rawTarget);
  if (!target) return;
  if (target.kind === "id") {
    const id = nonEmptyString(target.id);
    if (id) edges.push({ targetKind: "AGENT", targetId: id, usage: "projection.agent" });
    return;
  }
  if (target.kind === "preset") {
    const agentKind = nonEmptyString(target.agentKind);
    if (agentKind) edges.push({ targetKind: "AGENT", targetId: `preset:${agentKind}`, usage: "projection.agent" });
  }
}

function collectPlacementCandidates(edges: ProductReferenceEdge[], rawCandidates: unknown) {
  const candidates = asRecord(rawCandidates);
  if (!candidates) return;
  if (Array.isArray(candidates.panelIds)) {
    for (const id of candidates.panelIds) {
      const targetId = nonEmptyString(id);
      if (targetId) edges.push({ targetKind: "PANEL", targetId, usage: "member.panel" });
    }
  }
  if (Array.isArray(candidates.projectionIds)) {
    for (const id of candidates.projectionIds) {
      const targetId = nonEmptyString(id);
      if (targetId) edges.push({ targetKind: "PROJECTION", targetId, usage: "member.projection" });
    }
  }
}

function collectFixedMemberTarget(edges: ProductReferenceEdge[], rawTarget: unknown) {
  const target = asRecord(rawTarget);
  if (!target) return;
  const panelId = nonEmptyString(target.panelId);
  if (panelId) edges.push({ targetKind: "PANEL", targetId: panelId, usage: "member.panel" });
  const projectionId = nonEmptyString(target.projectionId);
  if (projectionId) edges.push({ targetKind: "PROJECTION", targetId: projectionId, usage: "member.projection" });
}

/**
 * Extract structured outbound reference edges from a panel definition.
 * Tolerates incomplete or damaged stored definitions on a best-effort basis without throwing.
 */
export function extractPanelReferenceEdges(definition: unknown): ProductReferenceEdge[] {
  const root = asRecord(definition);
  const manifest = asRecord(root?.manifest);
  if (!manifest) return [];

  const edges: ProductReferenceEdge[] = [];
  const state = asRecord(manifest.state);
  const members = asRecord(manifest.members);
  const components = asRecord(manifest.components);

  if (members) {
    for (const rawMember of Object.values(members)) {
      const member = asRecord(rawMember);
      const target = asRecord(member?.target);
      if (!target) continue;
      collectFixedMemberTarget(edges, target);
      if (nonEmptyString(target.fromState)) {
        const candidates = asRecord(target.candidates);
        collectPlacementCandidates(edges, candidates);
        if (candidates?.rule === "objectDetail" && state) {
          const stateField = asRecord(state[target.fromState as string]);
          const objectTypes = new Set<string>();
          const fieldType = asRecord(stateField?.type);
          if (fieldType?.kind === "object" || fieldType?.kind === "object-union") {
            collectPortObjectTypes(objectTypes, fieldType);
          }
          for (const className of objectTypes) {
            edges.push({ targetKind: "OBJECT_TYPE", targetId: className, usage: "panel.object-detail-class" });
          }
        }
      }
    }
  }

  if (state) {
    for (const rawField of Object.values(state)) {
      const field = asRecord(rawField);
      const fieldType = asRecord(field?.type);
      if (fieldType?.kind !== "placement") continue;
      collectPlacementCandidates(edges, fieldType.candidates);
      const defaultPlacement = asRecord(field?.default);
      if (defaultPlacement) collectFixedMemberTarget(edges, defaultPlacement.target);
    }
  }

  if (components) {
    for (const rawComponentId of Object.values(components)) {
      const componentId = nonEmptyString(rawComponentId);
      if (componentId) edges.push({ targetKind: "COMPONENT", targetId: componentId, usage: "member.component" });
    }
  }

  return normalizeProductReferenceEdges(edges);
}

/**
 * Extract structured outbound reference edges from a projection definition.
 * Tolerates incomplete or damaged stored definitions on a best-effort basis without throwing.
 */
export function extractProjectionReferenceEdges(definition: unknown): ProductReferenceEdge[] {
  const def = asRecord(definition);
  if (!def) return [];

  const edges: ProductReferenceEdge[] = [];
  const objectTypes = new Set<string>();
  const inputs = asRecord(def.inputs) ?? {};

  const componentId = nonEmptyString(def.componentId);
  if (componentId) {
    edges.push({ targetKind: "COMPONENT", targetId: componentId, usage: "projection.component" });
  }

  const data = asRecord(def.data);
  if (data) {
    for (const rawDatum of Object.values(data)) {
      const datum = asRecord(rawDatum);
      const source = asRecord(datum?.source);
      if (!source) continue;

      const typeSource = asRecord(source.type);
      if (typeSource) {
        const typeId = nonEmptyString(typeSource.id);
        if (typeSource.kind === "Interface" && typeId) {
          edges.push({ targetKind: "INTERFACE", targetId: typeId, usage: "projection.interface" });
        } else {
          addConcreteObjectType(objectTypes, typeSource.id);
        }
        continue;
      }

      const objectSource = asRecord(source.object);
      if (!objectSource) continue;

      const literal = asRecord(objectSource.literal);
      if (literal) {
        const className = nonEmptyString(literal.className);
        const primaryKey = nonEmptyString(literal.primaryKey);
        if (className) addConcreteObjectType(objectTypes, className);
        if (className && primaryKey) {
          if (className === DASHBOARD_CARD) {
            edges.push({ targetKind: "DASHBOARD_CARD", targetId: primaryKey, usage: "projection.dashboard-card" });
          } else if (className === METRIC_VIEW) {
            edges.push({ targetKind: "METRIC", targetId: primaryKey, usage: "projection.metric" });
          } else if (className === AGENT_DEFINITION) {
            edges.push({ targetKind: "AGENT", targetId: primaryKey, usage: "projection.agent" });
          } else if (className === FUNCTION) {
            edges.push({ targetKind: "READ_FUNCTION", targetId: primaryKey, usage: "projection.read-function" });
          } else if (className === ACTION) {
            edges.push({ targetKind: "ACTION", targetId: primaryKey, usage: "projection.action" });
          }
        }
      } else if (typeof objectSource.input === "string") {
        collectPortObjectTypes(objectTypes, inputs[objectSource.input]);
      }
    }
  }

  const operations = asRecord(def.operations);
  if (operations) {
    for (const rawBinding of Object.values(operations)) {
      const binding = asRecord(rawBinding);
      if (!binding || typeof binding.unmappedInput === "string") continue;

      const target = asRecord(binding.target);
      if (target) {
        const literal = asRecord(target.literal);
        if (literal) {
          addConcreteObjectType(objectTypes, literal.className);
        } else if (typeof target.input === "string") {
          collectPortObjectTypes(objectTypes, inputs[target.input]);
        }
      }

      const operation = asRecord(binding.operation);
      if (operation) {
        const opId = nonEmptyString(operation.id);
        if (operation.kind === "Action" && opId) {
          edges.push({ targetKind: "ACTION", targetId: opId, usage: "projection.action" });
        } else if (operation.kind === "PlatformOperation" && opId) {
          addConcreteObjectType(objectTypes, platformOperationOwners.get(opId));
        }
      }
    }
  }

  const metricId = nonEmptyString(def.metricId);
  if (metricId) {
    edges.push({ targetKind: "METRIC", targetId: metricId, usage: "projection.metric" });
    objectTypes.add(METRIC_VIEW);
  }

  const conversationEntry = asRecord(def.conversationEntry);
  if (conversationEntry) {
    collectAgentTarget(edges, conversationEntry.target);
  }

  const config = asRecord(def.config);
  const rowActions = asRecord(config?.rowActions);
  if (Array.isArray(rowActions?.items)) {
    for (const rawItem of rowActions.items) {
      const item = asRecord(rawItem);
      if (item?.kind === "conversation") {
        collectAgentTarget(edges, item.target);
      }
    }
  }

  for (const objectType of objectTypes) {
    edges.push({ targetKind: "OBJECT_TYPE", targetId: objectType, usage: "projection.object-type" });
  }

  return normalizeProductReferenceEdges(edges);
}

/** Extract structured outbound reference edges for an object-detail panel mapping. */
export function extractObjectDetailReferenceEdges(className: string, panelId: string): ProductReferenceEdge[] {
  const edges: ProductReferenceEdge[] = [];
  const normalizedClassName = nonEmptyString(className);
  const normalizedPanelId = nonEmptyString(panelId);
  if (normalizedPanelId) {
    edges.push({ targetKind: "PANEL", targetId: normalizedPanelId, usage: "object-detail.panel" });
  }
  if (normalizedClassName) {
    edges.push({ targetKind: "OBJECT_TYPE", targetId: normalizedClassName, usage: "object-detail.object-type" });
  }
  return normalizeProductReferenceEdges(edges);
}

/**
 * Extract structured outbound reference edges from an assistant agent definition.
 * Emits `agent.skill` edges for domain skills only; delegation targets and entry defaultAgent
 * are intentionally non-blocking per architectural boundary ruling 1188.
 */
export function extractAgentReferenceEdges(definition: unknown): ProductReferenceEdge[] {
  const def = asRecord(definition);
  if (!def || !Array.isArray(def.skills)) return [];
  const edges: ProductReferenceEdge[] = [];
  for (const rawSkill of def.skills) {
    const skill = asRecord(rawSkill);
    const namespace = asRecord(skill?.namespace);
    if (namespace?.kind !== "domain") continue;
    const name = nonEmptyString(skill?.name);
    if (name) {
      edges.push({ targetKind: "SKILL", targetId: name, usage: "agent.skill" });
    }
  }
  return normalizeProductReferenceEdges(edges);
}
