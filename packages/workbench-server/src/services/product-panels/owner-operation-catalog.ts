import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import catalog from "./owner-operation-catalog.generated.json" with { type: "json" };

export type DeclaredOperation = RuntimeJsonObject;

// Generated from the Java owners by Maven's export-panel-operation-catalog goal.
export const ownerOperationCatalog = catalog as {
  operations: DeclaredOperation[];
  locales: Record<string, Record<string, string>>;
};
