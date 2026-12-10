import { createHash } from "node:crypto";
import type {
  BuiltinProductPanelInput,
  BuiltinProductProjectionInput,
  ProductDefinitionChangedEvent,
} from "@ontomato/contracts/product-panels";

export type BuiltinProductKind = ProductDefinitionChangedEvent["target"]["kind"];

export interface BuiltinProductRow {
  readonly id: string;
  readonly domainId: null;
  readonly ownerId: null;
  readonly definition: Record<string, unknown>;
  readonly revision: 1;
  readonly createdAt: Date;
  readonly updatedAt: Date;
  readonly storageVersion: string;
}

export interface BuiltinProductsRegistry {
  readonly panels: ReadonlyMap<string, BuiltinProductRow>;
  readonly projections: ReadonlyMap<string, BuiltinProductRow>;
  readonly panelList: readonly BuiltinProductRow[];
  readonly projectionList: readonly BuiltinProductRow[];
  readonly loaded: boolean;
  readonly loadedAt: Date | null;
}

const EMPTY_REGISTRY: BuiltinProductsRegistry = Object.freeze({
  panels: new Map<string, BuiltinProductRow>(),
  projections: new Map<string, BuiltinProductRow>(),
  panelList: Object.freeze([]),
  projectionList: Object.freeze([]),
  loaded: false,
  loadedAt: null,
});

let currentRegistry: BuiltinProductsRegistry = EMPTY_REGISTRY;

function compareAscii(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

function buildProductRow(
  id: string,
  definition: BuiltinProductPanelInput | BuiltinProductProjectionInput,
  loadedAt: Date,
): BuiltinProductRow {
  const storageVersion = createHash("sha256").update(JSON.stringify(definition)).digest("hex");
  return Object.freeze({
    id,
    domainId: null,
    ownerId: null,
    definition: definition as unknown as Record<string, unknown>,
    revision: 1 as const,
    createdAt: loadedAt,
    updatedAt: loadedAt,
    storageVersion,
  });
}

export function setBuiltinProductsRegistry(
  panels: ReadonlyMap<string, BuiltinProductPanelInput>,
  projections: ReadonlyMap<string, BuiltinProductProjectionInput>,
  loadedAt = new Date(),
): BuiltinProductsRegistry {
  const panelEntries = [...panels.entries()]
    .sort(([left], [right]) => compareAscii(left, right))
    .map(([id, definition]): [string, BuiltinProductRow] => [id, buildProductRow(id, definition, loadedAt)]);
  const projectionEntries = [...projections.entries()]
    .sort(([left], [right]) => compareAscii(left, right))
    .map(([id, definition]): [string, BuiltinProductRow] => [id, buildProductRow(id, definition, loadedAt)]);

  const panelMap = new Map<string, BuiltinProductRow>(panelEntries);
  const projectionMap = new Map<string, BuiltinProductRow>(projectionEntries);

  currentRegistry = Object.freeze({
    panels: panelMap,
    projections: projectionMap,
    panelList: Object.freeze(panelEntries.map(([, row]) => row)),
    projectionList: Object.freeze(projectionEntries.map(([, row]) => row)),
    loaded: true,
    loadedAt,
  });
  return currentRegistry;
}

export function resetBuiltinProductsRegistry(): void {
  currentRegistry = EMPTY_REGISTRY;
}

/** Synchronously read the current process-local read-only builtin products registry. */
export function readBuiltinProductsRegistry(): BuiltinProductsRegistry {
  return currentRegistry;
}

/** Look up one built-in panel or projection from the in-memory registry. */
export function getBuiltinProduct(kind: BuiltinProductKind, id: string): BuiltinProductRow | undefined {
  return kind === "panel" ? currentRegistry.panels.get(id) : currentRegistry.projections.get(id);
}

/** Look up multiple built-in panels or projections by ID from the in-memory registry. */
export function getBuiltinProducts(kind: BuiltinProductKind, ids: readonly string[]): Map<string, BuiltinProductRow> {
  const source = kind === "panel" ? currentRegistry.panels : currentRegistry.projections;
  const result = new Map<string, BuiltinProductRow>();
  for (const id of ids) {
    const row = source.get(id);
    if (row) result.set(id, row);
  }
  return result;
}

/** List all built-in panels or projections in deterministic ID order from the in-memory registry. */
export function listBuiltinProducts(kind: BuiltinProductKind): readonly BuiltinProductRow[] {
  return kind === "panel" ? currentRegistry.panelList : currentRegistry.projectionList;
}

/** Check whether a built-in panel or projection ID is registered in memory. */
export function hasBuiltinProduct(kind: BuiltinProductKind, id: string): boolean {
  return kind === "panel" ? currentRegistry.panels.has(id) : currentRegistry.projections.has(id);
}

/** Alias of `hasBuiltinProduct` for callers checking registration membership. */
export function isBuiltinProductRegistered(kind: BuiltinProductKind, id: string): boolean {
  return hasBuiltinProduct(kind, id);
}
