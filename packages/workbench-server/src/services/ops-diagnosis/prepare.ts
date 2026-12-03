import { ARTIFACT_MARKDOWN_PROMPT } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeStartRunRequest } from "@ontomato/contracts/agent-runtime";
import type { RuntimeBusinessCallbacks } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { environment } from "../../config/environment";
import { renderPrompt } from "../../core/prompts/loader";
import { resolveLocale } from "../../i18n";
import { runDefinition } from "../../platform/agent-runtime/runtime";
import { agentVisibilityPrompt } from "../agent-host/visibility";
import { callbackCredential } from "../agent-runtime/callback-credential";
import type { AssistantPreparation } from "../assistant/prepare";
import { publishPlatformSkillsForLocale, validateCurrentPageContext } from "../assistant/skills";
import { OPS_DIAGNOSIS } from "./definition";

/**
 * Prepares an operations diagnosis turn on the unified `assistant_sessions` host.
 * Dispatched by agent definition `kind === "ops-diagnosis"` rather than a hardcoded agent ID.
 */
export async function prepareOpsDiagnosisRun({
  a,
  turn,
  input,
  owner,
  credentials,
  executionCredentials,
  pageSkillContext,
  reader,
}: AssistantPreparation): Promise<RuntimeStartRunRequest> {
  const language = resolveLocale(credentials.locale);
  const [published, pagePrepared] = await Promise.all([
    publishPlatformSkillsForLocale(OPS_DIAGNOSIS.skills, language),
    pageSkillContext ? validateCurrentPageContext(owner.domainId, credentials, pageSkillContext, owner.userId) : Promise.resolve(null),
  ]);
  const { skills, callbacks } = published;
  const pageControl = callbacks.has("page-control");
  const diagnosisEvidence = callbacks.has("diagnosis-evidence");
  const instructions = [
    renderPrompt("diagnosis-agent.main.system", {}, language),
    ARTIFACT_MARKDOWN_PROMPT,
    ...(reader ? [agentVisibilityPrompt(reader)] : []),
    ...(pagePrepared
      ? [`Current panel placement for this turn (data):\n${JSON.stringify(pagePrepared)}`]
      : []),
  ].join("\n\n");
  const definition = runDefinition(
    instructions,
    a.model_selection,
    skills,
    language,
    [],
    pageControl,
  );
  definition.agentId = a.id;
  definition.delegationTargets = a.delegation_targets ?? [...OPS_DIAGNOSIS.delegationTargets];

  const callbackRoot = environment.agentRuntime().callbackUrl.replace(/\/$/, "");
  const expiresAt = Date.now() + definition.sandbox.limits.wallTimeMs;
  // Live diagnosis runs (interactive UI, scheduled inspections, and external MCP) always execute as the
  // initiating caller (`executionCredentials === credentials`). Using `executionCredentials` preserves that
  // identity while honoring an explicit preview execution actor when invoked from a preview run.
  const businessCallbacks: RuntimeBusinessCallbacks = {
    ...(diagnosisEvidence
      ? (() => {
          const evidenceUrl = callbackRoot + "/api/observe/evidence";
          return {
            workbench: {
              owner: "workbench" as const,
              baseUrl: evidenceUrl,
              pathPrefix: new URL(evidenceUrl).pathname,
              credentialHeader: "X-Ontomato-Callback-Credential",
              credential: callbackCredential({
                scope: { purpose: "diagnosis-evidence" },
                runId: turn.id,
                expiresAt,
                token: executionCredentials.token ?? "",
                apiKey: executionCredentials.apiKey ?? "",
              }).value,
            },
          };
        })()
      : {}),
    ...(pageControl
      ? (() => {
          const panelPath = `/api/assistant/executions/${turn.id}/panels`;
          const panelUrl = callbackRoot + panelPath;
          return {
            panelOperations: {
              owner: "workbench" as const,
              baseUrl: panelUrl,
              pathPrefix: new URL(panelUrl).pathname,
              credentialHeader: "X-Ontomato-Callback-Credential",
              credential: callbackCredential({
                scope: { purpose: "execution", capability: "panels" },
                runId: turn.id,
                expiresAt,
                token: executionCredentials.token ?? "",
                apiKey: executionCredentials.apiKey ?? "",
              }).value,
            },
          };
        })()
      : {}),
  };

  return {
    language,
    input,
    definition,
    businessCallbacks,
  };
}
