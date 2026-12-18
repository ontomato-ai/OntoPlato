import type { RuntimeRun } from "@ontomato/contracts/agent-runtime";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { config } from "../../config/application";
import { environment } from "../../config/environment";
import { backendPost, buildBackendHeaders } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { APP_BUILDER_SKILL } from "../app-builder/definition";
import { restoreAgentCaller } from "../agent-host/caller";
import { authoringAdoptionResponseSchema, type AuthoringKind, type AuthoringHostRun, type AuthoringHistoricalRun, type authoringOperations } from "@ontomato/contracts/authoring";
import { loadedSkillVersion } from "./skills";
import { agentExecutionCredentials, ownedRun } from "./execution";
import type { AssistantOwner } from "./store";

const AUTHORING_PATH = "/ontology/ai/generation/platform";
const CAPABILITY_BUILDER_SKILL = platformSkillRef("ontoplato-capability-builder");
export type AuthoringOperation = keyof typeof authoringOperations.action;

const draftKinds = new Map<string, AuthoringKind>([
  ["action.create", "action"],
  ["action.update", "action"],
  ["metric-view.create", "metric-view"],
  ["metric-view.update", "metric-view"],
]);

export function authoringDraftKind(operation: string) {
  return draftKinds.get(operation);
}

function java(path: string, domainId: string, body: unknown, credentials: AssistantCredentials = {}) {
  return backendPost("ontology-authoring", config.dataQuery.baseUrl.replace(/\/$/u, "") + AUTHORING_PATH + path, body, {
    headers: {
      ...buildBackendHeaders(credentials.token, undefined, credentials.locale, credentials.apiKey),
      "X-Domain-Id": domainId,
      "X-Ontomato-Query-Service-Token": environment.agentRuntime().queryServiceToken,
    },
    retries: 1,
    errorDetailLimit: 4096,
  });
}

async function capabilityAuthoringRun(
  owner: AssistantOwner,
  runId: string,
  sessionId?: string,
  activeRun?: RuntimeRun,
) {
  const { run, turn } = await ownedRun(owner, runId, activeRun);
  const channel = run.channel;
  if (!channel || channel.agent.providerId !== "workbench" || run.sessionId !== turn.session_id ||
      (sessionId && run.sessionId !== sessionId) || !turn.admitted) {
    throw new HttpError(404, "Authoring run not found", "NOT_FOUND");
  }
  if (!loadedSkillVersion(APP_BUILDER_SKILL, run.resolvedSkills) &&
      !loadedSkillVersion(CAPABILITY_BUILDER_SKILL, run.resolvedSkills)) {
    throw new HttpError(403, "The App Builder or Capability Builder skill is required", "FORBIDDEN");
  }
  return {
    run,
    turn,
    authority: channel.authority,
    actor: channel.actor,
    agentId: channel.agent.agentId,
    binding: {
      hostId: "workbench" as const,
      sessionId: turn.session_id,
      runId,
      ownerId: owner.userId,
      executionUserId: run.executionUserId ?? owner.userId,
      domainId: owner.domainId,
      classNames: turn.class_names,
    },
  };
}

function requireActiveAuthoring({ run, turn }: Awaited<ReturnType<typeof capabilityAuthoringRun>>, activeRun?: RuntimeRun) {
  if ((!activeRun && run.status !== "running") || turn.settled) {
    throw new HttpError(409, "Authoring run is closed", "RUN_CLOSED");
  }
}

export async function executeAuthoring(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  runId: string,
  kind: AuthoringKind,
  operation: AuthoringOperation,
  input: unknown,
  sessionId?: string,
  activeRun?: RuntimeRun,
) {
  const authoring = await capabilityAuthoringRun(owner, runId, sessionId, activeRun);
  const { run, binding, actor, agentId } = authoring;
  if (operation === "read-test") {
    const result = await java(`/${kind}/read-test`, owner.domainId, { run: binding, input }, { locale: credentials.locale });
    return JSON.parse(result.text);
  }
  requireActiveAuthoring(authoring, activeRun);
  await restoreAgentCaller(actor, owner.domainId, false, credentials);
  const executor = await agentExecutionCredentials(agentId, run.executionUserId ?? null, owner, credentials);
  const target: AuthoringHostRun["target"] = { kind: "live" };
  const result = await java(`/${kind}/${operation}`, owner.domainId, { run: { ...binding, target }, input }, executor);
  return JSON.parse(result.text);
}

/** The accepting host supplies the original run and either its immutable draft or the actual save input. */
export async function adoptAuthoringDefinition(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  input: { sessionId: string; runId: string; kind: AuthoringKind; definition: Record<string, unknown> },
) {
  const { run, binding } = await capabilityAuthoringRun(owner, input.runId, input.sessionId);
  if (run.status === "stopped" && (run.stopReason !== "stop" || run.errorMessage)) {
    throw new HttpError(409, "Authoring run did not complete", "RUN_CLOSED");
  }
  return adoptDefinition(binding, input.kind, input.definition, credentials.locale);
}

/** The active authoring callback submits the exact definition it is about to deliver. */
export async function adoptAuthoringCallbackDefinition(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  runId: string,
  kind: AuthoringKind,
  definition: Record<string, unknown>,
  activeRun?: RuntimeRun,
) {
  const authoring = await capabilityAuthoringRun(owner, runId, undefined, activeRun);
  requireActiveAuthoring(authoring, activeRun);
  return adoptDefinition(authoring.binding, kind, definition, credentials.locale);
}

async function adoptDefinition(
  binding: AuthoringHistoricalRun,
  kind: AuthoringKind,
  definition: Record<string, unknown>,
  locale?: string,
) {
  const result = await java(`/${kind}/adopt`, binding.domainId, {
    run: binding,
    input: { definition },
  }, { locale });
  return authoringAdoptionResponseSchema.parse(JSON.parse(result.text));
}

export async function closeAuthoringRun(
  runId: string,
  sessionId: string,
  owner: AssistantOwner,
  outcome: "cancelled" | "terminal",
) {
  await java(`/${runId}/close`, owner.domainId, { sessionId, domainId: owner.domainId, ownerId: owner.userId, outcome });
}
