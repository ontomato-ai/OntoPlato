import type {
  RuntimeBusinessCallback,
  RuntimeBusinessCallbacks,
} from "@ontomato/contracts/agent-runtime-business-callbacks";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { environment } from "../../config/environment";
import { callbackCredential, type CallbackScope } from "../agent-runtime/callback-credential";
import type { AssistantOwner } from "./store";
import type { OntoplatoSkillCallback } from "@ontomato/contracts/agent-runtime-skills";

function sealedCallback(
  basePath: string,
  scope: CallbackScope,
  runId: string,
  initiatorCredentials: AssistantCredentials,
): RuntimeBusinessCallback {
  const root = environment.agentRuntime().callbackUrl.replace(/\/$/, "");
  const baseUrl = root + basePath;
  return {
    owner: "workbench", baseUrl, pathPrefix: new URL(baseUrl).pathname,
    credentialHeader: "X-Ontomato-Callback-Credential",
    credential: callbackCredential({
      scope,
      runId,
      token: initiatorCredentials.token ?? "",
      apiKey: initiatorCredentials.apiKey ?? "",
    }).value,
  };
}

/**
 * Declares run-scoped business callbacks outside the sandbox instead of injecting
 * URLs or user credentials into the persistent runtime environment.
 */
export function executionBusinessCallbacks(
  _owner: AssistantOwner,
  initiatorCredentials: AssistantCredentials,
  runId: string,
  options: { scope?: "full" | "authoring-only"; pageControl?: boolean; retrieval?: boolean; knowledgeSubmit?: boolean } = {},
): RuntimeBusinessCallbacks {
  const scope = options.scope ?? "full";
  const base = `/api/assistant/executions/${runId}`;
  const authoring = sealedCallback(`${base}/authoring`, { purpose: "execution", capability: "authoring" }, runId, initiatorCredentials);
  if (scope === "authoring-only") return { authoring };
  const workbench = sealedCallback(`${base}/workbench`, { purpose: "execution", capability: "workbench" }, runId, initiatorCredentials);
  const ontology = sealedCallback(`${base}/ontology`, { purpose: "execution", capability: "ontology" }, runId, initiatorCredentials);
  const panelCallbacks = options.pageControl ? {
    panelOperations: panelOperationsCallback(runId, initiatorCredentials),
  } : {};
  return {
    workbench,
    ontology,
    knowledge: sealedCallback(`${base}/knowledge`, { purpose: "execution", capability: "knowledge" }, runId, initiatorCredentials),
    ...panelCallbacks,
    authoring,
    ...(options.retrieval ? {
      retrieval: sealedCallback(`${base}/retrieval`, { purpose: "execution", capability: "retrieval" }, runId, initiatorCredentials),
    } : {}),
    ...(options.knowledgeSubmit ? {
      knowledgeSubmit: sealedCallback(`${base}/knowledge-submit`, { purpose: "execution", capability: "knowledge-submit" }, runId, initiatorCredentials),
    } : {}),
  };
}

/** Declares the session governance-window callback bound to the run's lifetime. */
export function governanceBusinessCallback(
  sessionId: string,
  runId: string,
  initiatorCredentials: AssistantCredentials,
): RuntimeBusinessCallback {
  const callbackPath = `/api/assistant/sessions/${sessionId}/governance-window`;
  return sealedCallback(callbackPath, { purpose: "governance", sessionId }, runId, initiatorCredentials);
}

/** Declares the initiator-bound panel operations callback; the route resolves the execution account after owner checks. */
export function panelOperationsCallback(runId: string, initiatorCredentials: AssistantCredentials): RuntimeBusinessCallback {
  return sealedCallback(`/api/assistant/executions/${runId}/panels`, { purpose: "execution", capability: "panels" }, runId, initiatorCredentials);
}

/** Declares the quality diagnosis evidence callback, read as the run's executing identity. */
export function diagnosisEvidenceCallback(runId: string, executionCredentials: AssistantCredentials): RuntimeBusinessCallback {
  return sealedCallback("/api/observe/evidence", { purpose: "diagnosis-evidence" }, runId, executionCredentials);
}

/** The skill callbacks a run prepared here can declare (`skillBusinessCallbacks`); a skill needing another is not loaded. */
export const RUN_SKILL_CALLBACKS: ReadonlySet<OntoplatoSkillCallback> = new Set<OntoplatoSkillCallback>([
  "retrieval", "knowledge-submit", "governance", "page-control", "diagnosis-evidence",
]);

/**
 * The callbacks a run declares from its skills: the run's own channels, and one for each callback a loaded skill names
 * in its `ontoplato.json`. Every agent whose skills are chosen by their declarations is wired this way; what each call
 * may do is decided where it lands, by the initiator's permissions.
 */
export function skillBusinessCallbacks(
  callbacks: ReadonlySet<OntoplatoSkillCallback>,
  run: { owner: AssistantOwner; credentials: AssistantCredentials; executionCredentials: AssistantCredentials; sessionId: string; runId: string },
): RuntimeBusinessCallbacks {
  const { owner, credentials, executionCredentials, sessionId, runId } = run;
  return {
    ...executionBusinessCallbacks(owner, credentials, runId, {
      pageControl: callbacks.has("page-control"),
      retrieval: callbacks.has("retrieval"),
      knowledgeSubmit: callbacks.has("knowledge-submit"),
    }),
    ...(callbacks.has("governance") && { governance: governanceBusinessCallback(sessionId, runId, credentials) }),
    ...(callbacks.has("diagnosis-evidence") && { diagnosisEvidence: diagnosisEvidenceCallback(runId, executionCredentials) }),
  };
}
