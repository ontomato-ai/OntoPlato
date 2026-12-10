import type { DeclaredOperation } from "./owner-operation";
import catalog from "../../../../data-engine-core/src/main/resources/paneloperations/owner-operation-catalog.generated.json" with { type: "json" };

// Generated from the Java owners by Maven's export-panel-operation-catalog goal.
export const ownerOperationCatalog = catalog as unknown as {
  operations: DeclaredOperation[];
  locales: Record<string, Record<string, string>>;
};
