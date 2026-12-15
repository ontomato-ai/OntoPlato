import { z } from "zod";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-types";
import { panelFormOptionSchema } from "@ontomato/contracts/form-fields";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { readViaJava } from "../product-panels/java-panel-reads";
import type { AssistantOwner } from "./store";

/**
 * The model and reasoning level choices the model settings owner offers an agent form for the selection it holds, each
 * option's value a selection; the warning reports a held selection no longer offered.
 */
export const modelChoicesSchema = z.object({
  options: z.array(panelFormOptionSchema),
  warning: z.string().min(1).optional(),
}).strict();
export type ModelChoices = z.infer<typeof modelChoicesSchema>;

export const knowledgeSpaceOptionsSchema = z.array(panelFormOptionSchema);
export type KnowledgeSpaceOptions = z.infer<typeof knowledgeSpaceOptionsSchema>;

/** The model settings owner's choices for the selection an agent definition form holds. */
export async function readModelChoices(
  { userId, domainId }: AssistantOwner, credentials: AssistantCredentials, modelSelection: unknown,
): Promise<ModelChoices> {
  const { results: [result] } = await readViaJava({ userId, domainId }, [{
    source: { kind: "direct" },
    call: { type: AGENT_DEFINITION, name: "modelChoices", parameters: { modelSelection: modelSelection as RuntimeJsonValue } },
  }], credentials);
  if (result?.status !== "ready")
    throw new HttpError(502, "The model settings owner did not return the model choices", "DEPENDENCY_UNAVAILABLE");
  return modelChoicesSchema.parse(result.payload);
}

/** Readable knowledge space choices returned by the Java form owner for the caller. */
export async function readKnowledgeSpaceOptions(
  { userId, domainId }: AssistantOwner, credentials: AssistantCredentials,
): Promise<KnowledgeSpaceOptions> {
  const { results: [result] } = await readViaJava({ userId, domainId }, [{
    source: { kind: "direct" },
    call: { type: AGENT_DEFINITION, name: "knowledgeSpaceOptions", parameters: {} },
  }], credentials);
  if (result?.status !== "ready")
    throw new HttpError(502, "The form owner did not return knowledge space options", "DEPENDENCY_UNAVAILABLE");
  return knowledgeSpaceOptionsSchema.parse(result.payload);
}

/** Platform-owned system prompt for the ontology Data Retrieval system agent. */
export async function readRetrieverSystemPrompt(
  { userId, domainId }: AssistantOwner, credentials: AssistantCredentials,
): Promise<string> {
  const { results: [result] } = await readViaJava({ userId, domainId }, [{
    source: { kind: "direct" },
    call: { type: AGENT_DEFINITION, name: "retrieverPrompt", parameters: {} },
  }], credentials);
  if (result?.status !== "ready")
    throw new HttpError(502, "The ontology owner did not return the retriever system prompt", "DEPENDENCY_UNAVAILABLE");
  return z.string().parse(result.payload);
}
