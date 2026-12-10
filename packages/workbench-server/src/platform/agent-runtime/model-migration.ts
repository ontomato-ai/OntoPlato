import { modelMigrationMapSchema, migrateModelReference } from "@ontomato/contracts/model-migration";
import { extractAgentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import {
  listStoredProducts,
  parseProductStorageConflict,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { createLogger } from "../../logging/logger";

const logger = createLogger("model-migration");
let timer: ReturnType<typeof setTimeout> | undefined;
let stopped = false;

/** CAS updates via expectedRevision preserve selections edited while the runtime mapping was being fetched. */
export async function migrateWorkbenchModels() {
  const { items } = await listStoredProducts({
    allDomains: true,
    kind: "AGENT",
    includeDefinition: true,
  });
  const unmigratedByDomain = new Map<string, typeof items>();
  for (const record of items) {
    if (record.definition?.modelReferenceMigrated !== false) continue;
    const list = unmigratedByDomain.get(record.domainId) ?? [];
    list.push(record);
    unmigratedByDomain.set(record.domainId, list);
  }
  for (const [domain, records] of unmigratedByDomain) {
    const mapping = modelMigrationMapSchema.parse(
      await new RuntimeClient(domain).request("/v1/models/migration-map", "GET", undefined, undefined, AbortSignal.timeout(30000)),
    );
    for (const record of records) {
      const def = record.definition as Record<string, unknown>;
      const selection = def.modelSelection as { modelId?: string | null } | undefined;
      const before = selection?.modelId ?? null;
      const after = migrateModelReference(before, mapping);
      const nextDef: Record<string, unknown> = {
        ...def,
        modelSelection: { modelId: after },
        modelReferenceMigrated: true,
      };
      try {
        await upsertStoredProduct({
          domainId: domain,
          kind: "AGENT",
          id: record.id,
          ownerId: record.ownerId,
          name: record.name,
          status: record.status,
          expectedRevision: record.revision,
          definition: nextDef,
          references: extractAgentReferenceEdges(nextDef),
        });
      } catch (error) {
        if (parseProductStorageConflict(error)?.kind === "REVISION_CONFLICT") continue;
        throw error;
      }
    }
  }
}

export function startModelMigration() {
  stopped = false;
  const attempt = async () => {
    try { await migrateWorkbenchModels(); }
    catch {
      logger.warn("Model selection upgrade is waiting for the runtime");
      if (!stopped) { timer = setTimeout(() => { void attempt(); }, 30000); timer.unref(); }
    }
  };
  void attempt();
}

export function stopModelMigration() { stopped = true; clearTimeout(timer); }
