import { skillsDeclareCallback } from "../assistant/skills";
import { recentUserMessages } from "../assistant/user-quotes";
import { OntologyRetrievalClient } from "../assistant/ontology-retrieval";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import path from "node:path";
import { isAppBuilderKind } from "../app-builder/definition";
import { isRetrievalKind } from "../assistant/system-agent-policy";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { agentPrepareRequestSchema, agentProviderExecutionSchema, agentProviderListRequestSchema } from "@ontomato/contracts/agent-channel";
import { assistantService } from "../assistant/service";
import { assistantName, assistantDescription } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { allowedAgents } from "../assistant/authorization";
import { restoreAgentCaller } from "./caller";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { presentationCallback } from "./presentation";

export const agentChannelService = {
  async list(raw: unknown, domain: string, supplied: AssistantCredentials = {}) {
    const body = agentProviderListRequestSchema.parse(raw);
    if (body.providerId !== "workbench") throw new HttpError(404, "Agent provider not found", "NOT_FOUND");
    const { credentials } = await restoreAgentCaller(body.actor, domain, false, supplied);
    const listedIds = body.listedAgentIds ? new Set(body.listedAgentIds) : null;
    const agents = [];
    const enabled = (await assistantStore.channelAgents(domain))
      .filter(agent => agent.enabled && !isRetrievalKind(agent.kind));
    const allowed = listedIds
      ? enabled.filter(agent => listedIds.has(agent.id))
      : await allowedAgents(enabled, "USE", credentials);
    if (!listedIds && body.agentId && !allowed.some(agent => agent.id === body.agentId)) {
      const denied = enabled.find(agent => agent.id === body.agentId);
      if (denied) {
        throw new HttpError(
          403,
          tForLocale(body.language, "agentChannel.useDenied", { agent: assistantName(denied, body.language) }),
          "AGENT_USE_DENIED",
        );
      }
    }
    for (const agent of allowed) {
      agents.push({
        ref: { providerId: "workbench", agentId: agent.id },
        name: assistantName(agent, body.language),
        description: assistantDescription(agent, body.language),
        ...(isAppBuilderKind(agent.kind)
          ? { contextSchema: { type: "object", properties: { workspaceId: { type: "string", format: "uuid" } }, required: ["workspaceId"], additionalProperties: false } }
          : {}),
      });
    }
    return { agents };
  },
  async prepare(raw: unknown, domain: string, supplied: AssistantCredentials = {}) {
    const body = agentPrepareRequestSchema.parse(raw), restored = await restoreAgentCaller(body.actor, domain, false, supplied);
    const owner = restored.owner, credentials = { ...restored.credentials, locale: body.language };
    const provider = body.agent.providerId;
    if (provider !== "workbench") throw new HttpError(404, "Agent provider not found", "NOT_FOUND");
    if (body.delegationGrant === "target-list" && body.requestedBy == null) {
      throw new HttpError(400, "delegationGrant requires a delegated run", "INVALID_REQUEST");
    }
    const skipUseCheck = body.delegationGrant === "target-list";
    if (body.mode === "steer") {
      await assistantService.ownRun(body.sessionId, body.runId, owner);
      const session = await assistantStore.session(body.sessionId, owner);
      await assistantService.admitAgent(session.agent_id, owner, credentials, body.authority, { skipUseCheck });
      if (body.input.role === "user" || (body.input.kind === "agent-answer" && "kind" in body.input.source && body.input.source.kind === "user")) {
        const turn = await assistantStore.turn(body.runId, owner);
        const client = new RuntimeClient(owner.domainId, undefined, owner.userId);
        const current = await client.status(body.runId);
        if (turn.retrieval_scope_id && await skillsDeclareCallback(owner.domainId, current.resolvedSkills.map(entry => entry.skill), "retrieval", credentials.locale)) {
          const messages = (await client.session(body.sessionId)).messages;
          await new OntologyRetrievalClient(owner, turn.retrieval_scope_id).updateUserQuotes(recentUserMessages(messages, body.inputId), credentials);
        }
      }
      return { accepted: true };
    }
    const prepared = await assistantService.prepare(body, owner, credentials);
    const callback = presentationCallback(provider, body, owner, credentials);
    if (callback) return { ...prepared, presentationCallback: callback };
    // A page reference or read callback can outlive the connected display.
    if (prepared.businessCallbacks?.panelOperations) {
      prepared.definition.systemPrompt += "\n\nNo live display is connected to this run. Page discovery and reads are available, but present, observe_display, fill_form and page_action are unavailable. If no installed skill command supports the requested change, stop and report what remains unsaved. Do not search for alternative endpoints or inspect callback credentials.";
    }
    return prepared;
  },
  async execution(raw: unknown, domain: string) {
    const body = agentProviderExecutionSchema.parse(raw), { owner, credentials } = await restoreAgentCaller(body.actor, domain, true);
    if (body.execution.session.providerId !== "workbench") throw new HttpError(404, "Agent provider not found", "NOT_FOUND");
    await assistantService.ownRun(body.execution.session.sessionId, body.execution.runId, owner);
    return { body, service: assistantService, owner, credentials };
  },
  async settle(raw: unknown, domain: string, _supplied: AssistantCredentials = {}) {
    const { body, owner } = await this.execution(raw, domain);
    await assistantService.settleTurn(body.execution.runId, owner, body.execution.session.sessionId);
    return { accepted: true };
  },
  async cancel(raw: unknown, domain: string, _supplied: AssistantCredentials = {}) {
    const { body, owner, credentials } = await this.execution(raw, domain);
    await assistantService.cancelScope(body.execution.runId, owner, credentials);
    return { accepted: true };
  },
  async read(raw: unknown, domain: string, _supplied: AssistantCredentials = {}) {
    const { body, service, owner } = await this.execution(raw, domain);
    if (body.fileId) {
      const artifact = await service.artifact(body.execution.session.sessionId, body.fileId, owner);
      if (artifact.runId !== body.execution.runId || !artifact.path.startsWith("outputs/")) throw new HttpError(404, "File was not delivered by this execution", "NOT_FOUND");
      return service.content(body.execution.session.sessionId, body.fileId, owner);
    }
    const snapshot = await service.readRun(body.execution.session.sessionId, body.execution.runId, owner);
    const status = snapshot.run.status === "running" ? "running" : snapshot.run.stopReason === "stop" ? "completed" : snapshot.run.stopReason === "aborted" ? "cancelled" : "failed";
    // A reply holds its credential chain until the checks of the datasets it cited and their candidates have ended.
    const settled = status !== "running" && await assistantService.qualitySettled(body.execution.runId, owner);
    return {
      settled,
      status,
      process: { mode: "inline", runtimeSessionId: snapshot.run.sessionId, runtimeRunId: snapshot.run.id },
      results: [],
      files: snapshot.artifacts
        .filter(file => file.runId === snapshot.run.id && file.path.startsWith("outputs/"))
        .map(file => ({
          id: file.id,
          name: path.posix.basename(file.path),
          mediaType: file.mediaType,
          href: `/platform/agent-channel/tasks/${snapshot.run.id}/files/${file.id}`,
        })),
    };
  },
};
