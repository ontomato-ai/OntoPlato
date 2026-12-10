import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { extractAgentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import { upsertStoredProduct } from "../../infrastructure/product-storage-client";
import { validateModelSelection } from "../../platform/agent-runtime/model-selection";
import { HttpError } from "../../utils/errors";
import { assistantStore, storedAgentDefinitionFromRow, type AssistantOwner } from "../assistant/store";

export async function saveOpsDiagnosisModel(owner: AssistantOwner, id: string, modelSelection: ModelSelection) {
  const agent = await assistantStore.opsDiagnosis(owner.domainId);
  if (!agent || agent.id !== id) throw new HttpError(404, "Quality diagnosis unavailable", "NOT_FOUND");
  await validateModelSelection(owner.domainId, modelSelection);
  const definition = {
    ...storedAgentDefinitionFromRow(agent),
    modelSelection,
    modelReferenceMigrated: true,
  };
  await upsertStoredProduct({
    domainId: owner.domainId,
    kind: "AGENT",
    id: agent.id,
    ownerId: agent.owner_id,
    name: definition.name,
    status: definition.enabled ? "ACTIVE" : "DISABLED",
    expectedRevision: agent.revision ?? null,
    definition: definition as unknown as Record<string, unknown>,
    references: extractAgentReferenceEdges(definition),
  });
  return { modelSelection };
}
