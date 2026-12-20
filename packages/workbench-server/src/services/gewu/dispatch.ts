import { createHmac, randomUUID } from "node:crypto";
import { HttpError } from "../../utils/errors";
import { admitEntryViaJava } from "../product-panels/java-panel-reads";
import { GEWU_ENTRY, GEWU_KIND, registeredModelingOperation, type AgentOperation, type ModelingOperation } from "./definition";
import { assistantStore } from "../assistant/store";
import type { ProductOwner } from "../product-governance/service-authentication";
import { signAssertion } from "../../api/routes/datagov-session";

export async function assertModelingSession(id: string, owner: ProductOwner, agentId?: string) {
  const session = await assistantStore.session(id, owner);
  const agent = await assistantStore.agent(session.agent_id, owner);
  if (!agent.enabled || agent.kind !== GEWU_KIND || (agentId !== undefined && agentId !== agent.id)
      || agent.execution_user_id || !agent.application_id || session.application_id !== agent.application_id)
    throw new HttpError(403, "Modeling agent access denied");
  // Only trust the application on the platform-owned system agent and its own session.
  if (agent.application_id === GEWU_ENTRY.applicationId) return GEWU_ENTRY;
  return { applicationId: agent.application_id, useId: "gewu-ontology", panelId: "gewu-modeling" };
}

export async function dispatchModeling(
  input: ModelingOperation | AgentOperation, owner: ProductOwner,
  credentials: Parameters<typeof admitEntryViaJava>[1], exchange: typeof fetch = fetch, admit = admitEntryViaJava,
  execution?: { session_id: string; run_id?: string },
  entry: typeof GEWU_ENTRY | { applicationId: string; useId: string; panelId: string } = GEWU_ENTRY,
) {
  const registration = registeredModelingOperation(input.operation);
  if (!registration) throw new HttpError(404, "Modeling operation not registered");
  if (registration.kind === "Action" && input.operation === "save_modeling_draft" && input.confirmed !== true)
    throw new HttpError(403, "Explicit draft confirmation required");
  if (registration.kind === "Action" && input.operation === "generate_session_draft"
      && (!execution?.session_id || !execution.run_id))
    throw new HttpError(403, "A bound agent run is required for draft generation");
  const decision = await admit(entry, credentials);
  if (decision.status !== "ready" || decision.viewer.domainId !== owner.domainId || decision.viewer.userId !== owner.userId)
    throw new HttpError(403, "Modeling entry access denied");
  const bridge = process.env.DATAGOV_ASSERTION_SECRET?.trim();
  const base = process.env.DATAGOV_API_URL?.trim().replace(/\/+$/, "");
  if (!bridge || Buffer.byteLength(bridge) < 32 || !base)
    throw new HttpError(503, "Modeling service unavailable");
  // Reuse the platform trust root, not the login signature or a separately deployed key.
  const key = createHmac("sha256", bridge).update("ontoplato/datagov/gewu.modeling.v1").digest("hex");
  if (Buffer.byteLength(JSON.stringify(input)) > 512 * 1024)
    throw new HttpError(413, "Modeling input too large");
  const { assertion } = signAssertion(key, {
    aud: "gewu.modeling.v1", domain: owner.domainId, user: String(owner.userId),
    request_id: randomUUID(), input, execution,
  }, 30);
  let response: Response;
  try {
    response = await exchange(base + "/api/v1/platform/gewu/modeling", {
      method: "POST", redirect: "error", signal: AbortSignal.timeout(30000),
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ assertion }),
    });
  } catch {
    throw new HttpError(502, "Modeling service unreachable");
  }
  if (!response.ok) {
    if (response.status === 409) throw new HttpError(409, input.operation === "save_modeling_draft"
        ? "Read the latest draft before saving" : "Verify the current project and ontology");
    throw new HttpError([403, 404, 422, 503].includes(response.status) ? response.status : 502, "Modeling operation refused");
  }
  const result = await response.json().catch(() => null);
  if (!result || result.operation !== input.operation || !result.data || typeof result.data !== "object")
    throw new HttpError(502, "Invalid modeling response");
  return { operation: input.operation, data: result.data };
}
