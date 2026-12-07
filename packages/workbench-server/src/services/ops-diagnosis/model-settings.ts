import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { getPostgresPool, qualifiedTable as table } from "../../infrastructure/postgres";
import { validateModelSelection } from "../../platform/agent-runtime/model-selection";
import { HttpError } from "../../utils/errors";
import { assistantStore, type AssistantOwner } from "../assistant/store";

export async function saveOpsDiagnosisModel(owner: AssistantOwner, id: string, modelSelection: ModelSelection) {
  const agent = await assistantStore.opsDiagnosis(owner.domainId);
  if (!agent || agent.id !== id) throw new HttpError(404, "Operations diagnosis unavailable", "NOT_FOUND");
  await validateModelSelection(owner.domainId, modelSelection);
  await getPostgresPool().query(
    `UPDATE ${table("assistant_agents")} SET model_selection=$3,model_reference_migrated=true WHERE domain_id=$1 AND id=$2`,
    [owner.domainId, id, JSON.stringify(modelSelection)],
  );
  return { modelSelection };
}
