import type { DeclaredOperation } from "./owner-operation";
import catalog from "./owner-operation-catalog.generated.json" with { type: "json" };

// Generated from the Java owners by Maven's export-panel-operation-catalog goal.
export const ownerOperationCatalog = catalog as {
  operations: DeclaredOperation[];
  locales: Record<string, Record<string, string>>;
};
