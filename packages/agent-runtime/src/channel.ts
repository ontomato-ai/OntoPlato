import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import { runtimeSkillKey } from "@ontomato/contracts/agent-runtime-skills";
import { z } from "zod";
import { agentChannelCommandSchema, agentDeliverySchema, agentProviderAcknowledgementSchema, agentSteerPreparationSchema, agentDirectorySchema, type AgentDelegationGrant, type AgentRunIntent, type AgentRunContext, type AgentExecutionRef, type AgentSessionRef, type AgentInput, type AgentNotification, type AgentPrepareRequest, type AgentActorRef, type AgentCredential , type AgentInputDelivery, type AgentRef } from "@ontomato/contracts/agent-channel";
import type { AgentSessionNoticeRequest, AgentUserQuestionRequest } from "@ontomato/contracts/agent-user-questions";
import { isDirectUserRun, MID_ROUND_RESULT_NOTIFICATION_FACT } from "@ontomato/contracts/agent-visibility";
import type { PresentationBinding } from "@ontomato/contracts/agent-presentation";
import { runtimeStartRunRequestSchema, type RuntimeRun } from "@ontomato/contracts/agent-runtime";
import type { RuntimeMessage, RuntimeToolDeclaration } from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { AgentTask } from "@ontomato/contracts/agent-tasks";
import type { PlatformTool } from "./platform-tools";
import type { AgentRuntime } from "./runtime";
import type { Scope, MessageRow } from "./store";
import { ChannelStore } from "./channel-store";
import { RuntimeError, safeMessage } from "./errors";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_CONVERSATION_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import { getServiceLogContext } from "@ontomato/service-logging";
import type { EgressApprovalChannelBridge } from "./egress";
import { runtimeLogger, runtimeDiagnostic } from "./logging";

const CHANNEL_TOOL_DESCRIPTION =
  "Communicate with authorized agents. Each op accepts only its own fields, and the server rejects any other. list: query. start: agent, message, title, context; creates an independent child session, returns only acceptance (taskId, sessionRef, status), and runs asynchronously—context is passed only as the target's contextSchema declares. Its completion, failure or cancellation wakes you with a status notification; read gives the final reply and delivered file references. wait: taskId; waits for that direct child and returns what input reached your run: its completion, failure or cancellation signal, its question, or user input. The signal only carries state; read the result explicitly. Do not poll with read or sleeping. send: session, message, steer, needsInput, replyTo, defaultAssumption, options; agent belongs to start only and must not be sent here. send addresses your creator or a child; any addressed input wakes an idle session or is consumed at a safe boundary. To add an ordinary message to a running recipient, set steer:true. replyTo is the id of a question the other party asked you, never a task id; it steers the answer into a running asker. Questions use needsInput with a default assumption and do not stop your work; options are allowed only with needsInput and mark exactly one isDefault, and session:\"parent\" in a conversation nobody delegated asks your user. read: taskId, view, cursor, limit; inspects an execution, reads its final reply and delivered file references, or its messages; not for polling progress. cancel: taskId; cancels the execution and its delegated descendants.";

const CHANNEL_TOOL_PARAMETERS: RuntimeJsonObject = {
  type: "object",
  required: ["op"],
  properties: {
    op: { type: "string" },
    agent: {
      type: "object",
      required: ["providerId", "agentId"],
      properties: { providerId: { type: "string" }, agentId: { type: "string" } },
    },
    session: {
      anyOf: [
        {
          type: "object",
          required: ["providerId", "sessionId"],
          properties: { providerId: { type: "string" }, sessionId: { type: "string" } },
        },
        { type: "string", const: "parent" },
      ],
    },
    message: { type: "string" },
    taskId: { type: "string" },
    query: { type: "string" },
    title: { type: "string" },
    context: { type: "object", patternProperties: { "^.*$": {} } },
    view: { type: "string" },
    cursor: { type: "number" },
    limit: { type: "number" },
    steer: { type: "boolean" },
    needsInput: { type: "boolean" },
    replyTo: { type: "string" },
    defaultAssumption: { type: "string" },
    options: {
      type: "array",
      items: {
        type: "object",
        required: ["label"],
        properties: {
          label: { type: "string" },
          description: { type: "string" },
          isDefault: { type: "boolean" },
        },
      },
    },
  },
};

/** Returns the engine-neutral declaration for the agent delegation channel tool. */
export function channelToolDeclaration(): RuntimeToolDeclaration {
  return {
    name: "agent",
    description: CHANNEL_TOOL_DESCRIPTION,
    parameters: CHANNEL_TOOL_PARAMETERS,
  };
}

function requestSignal(signal?: AbortSignal): AbortSignal {
  return signal ? AbortSignal.any([AbortSignal.timeout(30000), signal]) : AbortSignal.timeout(30000);
}

export interface ExternalAgentCaller { kind:"external";actor:AgentActorRef;authority:AgentRunContext["authority"];language:string;credential:AgentCredential }
export interface AgentProvider { id: string; hostId: string; url: string; token: string }
type AgentNameLookup = {
  agent: AgentRef;
  actor: AgentActorRef;
  domainId: string;
  language: string;
  executionUserId?: string | null;
  delegationGrant?: AgentDelegationGrant;
};
type Listener = () => void;
type SealedCancellation = { scope: Scope; intent: AgentRunIntent; cancelHost: boolean; wasStarting: boolean; next?: AgentRunIntent };

type RunInitialPage = { viewId: string; initialPage: NonNullable<PresentationBinding["initialPage"]> };

function isHumanPageActionInput(input: AgentInput): boolean {
  return input.role === "user"
    || (input.role === "notification" && input.kind === "agent-answer" && "kind" in input.source && input.source.kind === "user");
}

export class AgentChannel {
  readonly facts: ChannelStore;
  /** PI returns the same queued object; preserve its receipt identity in the event sink. */
  private listeners = new Map<string, Set<Listener>>();
  private chains = new Map<string, { credential: AgentCredential; executions: Set<string> }>();
  /** Conversation-scoped active page view; changes only on a new human page action or session/domain deletion. */
  private sessionPresentationViews = new Map<string, string>();
  /** One-shot page baseline captured by a human page action, scoped strictly to the new run it opened. */
  private runInitialPages = new Map<string, RunInitialPage>();
  private chainKey(channel: AgentRunContext) { return JSON.stringify([channel.actor.domainId,channel.root.session.providerId,channel.root.session.sessionId,channel.root.runId]); }
  private presentationSessionKey(domainId: string, session: AgentSessionRef) {
    return JSON.stringify([domainId, session.providerId, session.sessionId]);
  }
  private presentationRunKey(domainId: string, session: AgentSessionRef, runId: string) {
    return JSON.stringify([domainId, session.providerId, session.sessionId, runId]);
  }
  remember(channel: AgentRunContext, credential: AgentCredential) {
    this.chains.set(this.chainKey(channel), { credential, executions: this.chains.get(this.chainKey(channel))?.executions ?? new Set() });
  }
  private refreshPresentationView(
    domainId: string,
    session: AgentSessionRef,
    channel: AgentRunContext,
    presentationBinding?: PresentationBinding,
  ) {
    if (!presentationBinding || channel.requestedBy !== null || !isDirectUserRun(channel, session.sessionId)) return;
    this.sessionPresentationViews.set(this.presentationSessionKey(domainId, session), presentationBinding.viewId);
  }
  private rememberRunInitialPage(
    domainId: string,
    session: AgentSessionRef,
    runId: string,
    channel: AgentRunContext,
    presentationBinding?: PresentationBinding,
  ) {
    if (!presentationBinding?.initialPage || channel.requestedBy !== null || !isDirectUserRun(channel, session.sessionId)) return;
    this.runInitialPages.set(this.presentationRunKey(domainId, session, runId), {
      viewId: presentationBinding.viewId,
      initialPage: presentationBinding.initialPage,
    });
  }
  private dropRunInitialPage(intent: AgentRunIntent) {
    this.runInitialPages.delete(this.presentationRunKey(intent.channel.actor.domainId, intent.session, intent.id));
  }
  private resolvePresentationBinding(intent: AgentRunIntent): PresentationBinding | undefined {
    const runKey = this.presentationRunKey(intent.channel.actor.domainId, intent.session, intent.id);
    const initial = this.runInitialPages.get(runKey);
    this.runInitialPages.delete(runKey);
    if (intent.cancelled || !isDirectUserRun(intent.channel, intent.session.sessionId)) return undefined;
    const viewId = this.sessionPresentationViews.get(this.presentationSessionKey(intent.channel.actor.domainId, intent.session));
    if (!viewId) return undefined;
    return initial && initial.viewId === viewId
      ? { viewId, initialPage: initial.initialPage }
      : { viewId };
  }
  credential(channel: AgentRunContext) {
    const chain = this.chains.get(this.chainKey(channel));
    if (!chain) throw new RuntimeError(401,"CALLER_CREDENTIAL_INVALID","The initiating credential is no longer available; please start again");
    return chain.credential;
  }
  private retain(intent: AgentRunIntent) {
    if (!intent.cancelled) this.chains.get(this.chainKey(intent.channel))?.executions.add(intent.id);
  }
  private release(intent: AgentRunIntent) {
    this.dropRunInitialPage(intent);
    const key = this.chainKey(intent.channel), chain = this.chains.get(key);
    if (!chain) return;
    chain.executions.delete(intent.id);
    if (!chain.executions.size) this.chains.delete(key);
  }
  private async rootIntent(scope: Scope, sessionId: string, runId: string) {
    const intent = await this.facts.intent(scope, runId);
    if (intent.session.sessionId !== sessionId || !this.sameExecution(intent.channel.root, { session: intent.session, runId }))
      throw new RuntimeError(404, "NOT_FOUND", "Root execution not found");
    return intent;
  }
  async chainStatus(scope: Scope, sessionId: string, runId: string) {
    return this.runtime.locked(scope, sessionId, async () => {
      const { channel } = await this.rootIntent(scope, sessionId, runId);
      const root = channel.root.session;
      const executions = this.chains.get(this.chainKey(channel))?.executions;
      // The chain is settled when no live execution can still return a result to its root session.
      // The session lock pairs a root turn's stop with admission of any successor.
      let settled = true;
      for (const id of executions ?? []) {
        const { intent } = (await this.facts.task(scope.domainId, id))!;
        const canReturn = this.sameSession(intent.session, root)
          ? intent.status === "starting" || intent.status === "running"
          : await this.accessible(intent, root, scope.domainId);
        if (canReturn) {
          settled = false;
          break;
        }
      }
      return { settled, latestRunId: await this.facts.latestInChain(scope, channel.root) };
    });
  }
  async cancelChain(scope: Scope, sessionId: string, runId: string) {
    const { channel } = await this.rootIntent(scope, sessionId, runId);
    const executions = this.chains.get(this.chainKey(channel))?.executions;
    if (!executions) return;
    const sealed: SealedCancellation[] = [];
    const idleParents = new Map<string, AgentSessionRef>();
    for (const id of executions) {
      const entry = (await this.facts.task(scope.domainId, id))!;
      const parent = entry.intent.channel.requestedBy;
      if (parent && !executions.has(parent.runId)) idleParents.set(parent.runId, parent.session);
      sealed.push(await this.runtime.locked(entry.scope, entry.intent.session.sessionId,
        () => this.sealCancellation(entry.scope, entry.intent.id)));
    }
    // A delegator may have finished its turn while its children were still running.
    // Close its return path without cancelling already settled work at the provider.
    for (const [id, session] of idleParents) {
      const parentScope = this.scope(session, scope.domainId);
      await this.runtime.locked(parentScope, session.sessionId, () => this.sealCancellation(parentScope, id));
    }
    await this.cancelSealed(sealed);
  }
  /** Drop in-memory credentials and bindings rooted at a deleted session. */
  releaseSession(scope: Scope, sessionId: string) {
    const providerIds = new Set(
      (this.runtime.options.agentProviders ?? []).filter(p => p.hostId === scope.hostId).map(p => p.id),
    );
    for (const map of [this.chains, this.sessionPresentationViews, this.runInitialPages]) {
      for (const key of [...map.keys()]) {
        const [domainId, providerId, rootSessionId] = JSON.parse(key) as [string, string, string];
        if (domainId === scope.domainId && rootSessionId === sessionId && providerIds.has(providerId)) {
          map.delete(key);
        }
      }
    }
  }
  /** Drop all in-memory chains, bindings and listeners belonging to a deleted domain across all providers. */
  releaseDomain(domainId: string) {
    for (const map of [this.chains, this.sessionPresentationViews, this.runInitialPages]) {
      for (const key of [...map.keys()]) {
        const [entryDomainId] = JSON.parse(key) as [string];
        if (entryDomainId === domainId) map.delete(key);
      }
    }
    for (const key of [...this.listeners.keys()]) {
      const [scope] = JSON.parse(key) as [Scope];
      if (scope.domainId === domainId) this.listeners.delete(key);
    }
  }
  constructor(readonly runtime: AgentRuntime) { this.facts = new ChannelStore(runtime.store); }
  provider(id: string) {
    const provider = this.runtime.options.agentProviders?.find(p => p.id === id);
    if (!provider) throw new RuntimeError(404, "PROVIDER_NOT_REGISTERED", "Agent provider is not registered");
    return provider;
  }
  scope(ref: AgentSessionRef, domainId: string): Scope { return { hostId: this.provider(ref.providerId).hostId, domainId }; }
  private async post(port: { url: string; token: string }, path: string, body: unknown, domainId: string, credential?: AgentCredential, signal?: AbortSignal) {
    const deadline = requestSignal(signal);
    const response = await fetch(port.url.replace(/\/$/, "") + path, {
      method: "POST", redirect: "error", signal: deadline, headers: { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": port.token, "X-Domain-Id": domainId, ...(credential?.token ? {tk:credential.token} : {}), ...(credential?.apiKey ? {"X-API-Key":credential.apiKey} : {}) },
      body: JSON.stringify(body),
    }).catch(error => {
      if (deadline.aborted && !signal?.aborted)
        throw new RuntimeError(504, "AGENT_PROVIDER_TIMEOUT", "The agent provider preparation or callback timed out");
      throw error;
    });
    if (response.status === 401) throw new RuntimeError(401,"CALLER_CREDENTIAL_INVALID","The initiating credential is invalid or expired; please start again");
    const value = await response.json();
    if (!response.ok) {
      const failure = z.object({ error: z.object({ code: z.string(), message: z.string() }) }).parse(value);
      throw new RuntimeError(response.status, failure.error.code, failure.error.message);
    }
    return value;
  }
  private executionActor(intent: AgentRunIntent) {
    return intent.executionUserId ? {userId:intent.executionUserId,domainId:intent.channel.actor.domainId} : null;
  }
  private async directoryAgentName(lookup: AgentNameLookup, credential: AgentCredential, signal?: AbortSignal) {
    const { agent, actor, domainId, language, executionUserId, delegationGrant } = lookup;
    const provider = this.provider(agent.providerId);
    const directory = agentDirectorySchema.safeParse(await this.post(provider, "/list", {
      providerId: provider.id, actor,
      executionActor: executionUserId ? { userId: executionUserId, domainId } : null,
      language,
      agentId: agent.agentId,
      ...(delegationGrant === "target-list" ? { listedAgentIds: [agent.agentId] } : {}),
    }, domainId, credential, signal));
    if (!directory.success) throw new RuntimeError(502, "INVALID_PROVIDER_DIRECTORY", "The provider returned invalid agent directory entries or display names");
    const match = directory.data.agents.find(entry => entry.ref.providerId === agent.providerId && entry.ref.agentId === agent.agentId);
    if (!match) throw new RuntimeError(404, "AGENT_NOT_FOUND", "Agent is not in its provider directory");
    if (!match.name.trim()) throw new RuntimeError(502, "INVALID_PROVIDER_DIRECTORY", "The provider did not supply a display name for the agent");
    return match.name;
  }
  async file(intent:AgentRunIntent,fileId:string,signal?:AbortSignal) {
    const provider=this.provider(intent.session.providerId);
    const response=await fetch(provider.url.replace(/\/$/u,"")+"/read",{method:"POST",redirect:"error",signal:requestSignal(signal),headers:{"Content-Type":"application/json",Accept:"application/octet-stream","X-Ontomato-Query-Service-Token":provider.token,"X-Domain-Id":intent.channel.actor.domainId},body:JSON.stringify({execution:{session:intent.session,runId:intent.id},actor:intent.channel.actor,executionActor:this.executionActor(intent),fileId,...(intent.delegationGrant ? { delegationGrant: intent.delegationGrant } : {})})});
    if(!response.ok) { const failure=z.object({error:z.object({code:z.string(),message:z.string()})}).parse(await response.json());throw new RuntimeError(response.status,failure.error.code,failure.error.message); }
    return response;
  }
  async callback(intent: AgentRunIntent, action: "settle" | "read" | "cancel", signal?: AbortSignal) {
    const value = await this.post(this.provider(intent.session.providerId), "/" + action, { execution: { session: intent.session, runId: intent.id }, actor: intent.channel.actor, executionActor: this.executionActor(intent), ...(action === "read" && intent.delegationGrant ? { delegationGrant: intent.delegationGrant } : {}) }, intent.channel.actor.domainId, undefined, signal);
    return action === "read" ? value : agentProviderAcknowledgementSchema.parse(value);
  }
  private emitChange(scope: Scope, sessionId: string) { for (const listener of this.listeners.get(JSON.stringify([scope,sessionId])) ?? []) listener(); }
  private async announce(intent: AgentRunIntent) {
    const domain=intent.channel.actor.domainId;
    const sessions=new Map<string,AgentSessionRef>();
    const add=(session:AgentSessionRef)=>sessions.set(JSON.stringify([session.providerId,session.sessionId]),session);
    add(intent.session);add(intent.channel.root.session);
    let parent=intent.channel.requestedBy;
    while(parent) { add(parent.session);parent=(await this.facts.intent(this.scope(parent.session,domain),parent.runId)).channel.requestedBy; }
    for(const session of sessions.values()) {
      const scope = this.scope(session,domain);
      this.emitChange(scope,session.sessionId);
      if (session.sessionId !== intent.session.sessionId || session.providerId !== intent.session.providerId)
        this.runtime.publishSessionRun(scope, { type: "delegated_changed", sessionId: session.sessionId, runId: intent.channel.root.runId });
    }
  }
  subscribe(scope: Scope, sessionId: string, listener: Listener) {
    const id = JSON.stringify([scope,sessionId]), set = this.listeners.get(id) ?? new Set<Listener>();
    set.add(listener); this.listeners.set(id, set);
    return () => { set.delete(listener); if (!set.size) this.listeners.delete(id); };
  }
  async request(scope: Scope, sessionId: string, runId: string, channel: AgentRunContext, input: AgentInput, language: string, context: AgentRunIntent["context"] | undefined, credential: AgentCredential, inheritedExecutionUserId?:string|null, presentationBinding?: PresentationBinding) {
    if (scope.domainId !== channel.actor.domainId || this.provider(channel.agent.providerId).hostId !== scope.hostId)
      throw new RuntimeError(403, "CROSS_DOMAIN", "Agent identity and target must belong to the current domain and provider");
    await this.refusePreviewWrite(scope, sessionId, channel.authority);
    if (input.role === "notification" && input.kind === "agent-answer" && input.replyTo) {
      const egressHandled = await this.runtime.egressApprovals.tryHandleUserAnswer({
        scope,
        sessionId,
        inputId: runId,
        questionId: input.replyTo,
        selectedOption: input.selectedOption,
        respondentUserId: getServiceLogContext().userId ?? null,
        sessionRef: { providerId: channel.agent.providerId, sessionId },
      });
      if (egressHandled) return egressHandled;
      const question = await this.facts.question(scope.domainId,input.replyTo);
      if (question.recipient === "user") return this.answerUserQuestion(scope,sessionId,runId,channel,input,credential,presentationBinding);
    }
    const accepted=await this.accept({providerId:channel.agent.providerId,sessionId},channel.actor,input,{steer:true,web:{runId,channel,language,context,credential,executionUserId:inheritedExecutionUserId,
      presentationBinding: isHumanPageActionInput(input) && channel.requestedBy === null && isDirectUserRun(channel, sessionId) ? presentationBinding : undefined}});
    return {...accepted,delivery:accepted.delivery!};
  }
  /** Conversation writes use the latest identity; cancellation uses the already resolved run or intent. */
  async refusePreviewWrite(
    scope: Scope, sessionId: string, authority: Pick<AgentRunContext["authority"], "executionKind">,
    selectedKind?: AgentRunContext["authority"]["executionKind"],
  ) {
    if (authority.executionKind !== "preview") return;
    const targetKind = selectedKind ?? (await this.facts.latestOrNull(scope, sessionId))?.channel.authority.executionKind;
    if (targetKind === "live")
      throw new RuntimeError(422, PREVIEW_WRITE_FORBIDDEN, PREVIEW_CONVERSATION_WRITE_MESSAGE);
  }
  /** Service-only explicit human route, separate from an agent's ordinary needsInput command. */
  async userQuestion(scope: Scope, questionId: string, body: AgentUserQuestionRequest) {
    const sourceScope = this.scope(body.source.session,scope.domainId);
    if (sourceScope.hostId !== scope.hostId) throw new RuntimeError(403,"FORBIDDEN","Question source belongs to another provider");
    const intent = await this.facts.intent(sourceScope,body.source.runId);
    if (intent.session.sessionId !== body.source.session.sessionId) throw new RuntimeError(403,"FORBIDDEN","Question source session differs");
    const recipient = intent.channel.userRecipient;
    if (!recipient) throw new RuntimeError(409,"USER_SESSION_UNAVAILABLE","Execution has no authenticated human recipient");
    const targetScope = this.scope(recipient.session,scope.domainId);
    if (recipient.actor.domainId !== scope.domainId) throw new RuntimeError(403,"CROSS_DOMAIN","Human recipient belongs to another domain");
    const question: AgentNotification = {role:"notification",kind:"agent-question",recipient:"user",source:body.source,
      content:body.message,defaultAssumption:body.defaultAssumption,options:body.options,timestamp:Date.now()};
    await this.runtime.locked(targetScope,recipient.session.sessionId,async () => {
      const previous = await this.facts.receipt(targetScope,questionId);
      if (previous) {
        const message = previous.message;
        if (previous.sessionId !== recipient.session.sessionId || message.role !== "notification" || message.recipient !== "user" ||
          JSON.stringify(message.source) !== JSON.stringify(body.source) || message.content !== question.content ||
          message.defaultAssumption !== question.defaultAssumption || JSON.stringify(message.options) !== JSON.stringify(question.options))
          throw new RuntimeError(409,"IDEMPOTENCY_CONFLICT","User question changed");
        return;
      }
      await this.facts.receive(targetScope,recipient.session.sessionId,question,{id:questionId,outputRunId:intent.channel.root.runId});
    });
    await this.runtime.questionsChanged(targetScope,recipient.session.sessionId);
    this.emitChange(targetScope,recipient.session.sessionId);
    return {questionId,source:body.source,recipient};
  }
  /** Persist a display-only platform notice in session history and model context without waking a run. */
  async sessionNotice(scope: Scope, sessionId: string, noticeId: string, body: AgentSessionNoticeRequest) {
    let replayed = false;
    const notice = await this.runtime.locked(scope, sessionId, async () => {
      await this.runtime.store.session(scope, sessionId);
      const previous = await this.facts.receipt(scope, noticeId);
      if (previous) {
        const message = previous.message as AgentNotification;
        if (
          previous.sessionId !== sessionId
          || message.role !== "notification"
          || message.kind !== "session-notice"
          || message.content !== body.content
          || message.replyTo !== body.replyTo
        ) {
          throw new RuntimeError(409, "IDEMPOTENCY_CONFLICT", "Session notice changed");
        }
        replayed = true;
        return previous;
      }
      if (body.replyTo) {
        const question = await this.facts.receipt(scope, body.replyTo);
        if (
          !question
          || question.sessionId !== sessionId
          || question.message.role !== "notification"
          || question.message.kind !== "agent-question"
        ) {
          throw new RuntimeError(400, "INVALID_REPLY", "replyTo must identify a question in this conversation");
        }
      }
      const message: AgentNotification = {
        role: "notification",
        kind: "session-notice",
        source: { kind: "external" },
        ...(body.replyTo ? { replyTo: body.replyTo } : {}),
        content: body.content,
        timestamp: Date.now(),
      };
      const row = await this.facts.recordNotice(scope, sessionId, message, noticeId);
      await this.runtime.sessionContextChanged(scope, sessionId);
      return row;
    });
    if (!replayed) {
      await this.runtime.questionsChanged(scope, sessionId);
      this.emitChange(scope, sessionId);
    }
    return { notice, replayed, pendingQuestions: await this.facts.pendingQuestions(scope, sessionId) };
  }
  /** Bridge used by sandbox egress approvals to publish prompts and display-only settlement notices. */
  egressApprovalBridge(): EgressApprovalChannelBridge {
    return {
      publishQuestion: async ({
        questionId,
        recipientScope,
        recipientSessionId,
        rootRunId,
        source,
        message,
        defaultAssumption,
        options,
      }) => {
        const question: AgentNotification = {
          role: "notification",
          kind: "agent-question",
          recipient: "user",
          source,
          content: message,
          defaultAssumption,
          options,
          timestamp: Date.now(),
        };
        await this.runtime.locked(recipientScope, recipientSessionId, async () => {
          await this.facts.receive(recipientScope, recipientSessionId, question, {
            id: questionId,
            outputRunId: rootRunId,
          });
        });
        await this.runtime.questionsChanged(recipientScope, recipientSessionId);
        this.emitChange(recipientScope, recipientSessionId);
      },
      publishSettlementNotice: async ({ noticeId, recipientScope, recipientSessionId, questionId, content }) => {
        let replayed = false;
        const notice = await this.runtime.locked(recipientScope, recipientSessionId, async () => {
          await this.runtime.store.session(recipientScope, recipientSessionId);
          const previous = await this.facts.receipt(recipientScope, noticeId);
          if (previous) {
            replayed = true;
            return {
              id: previous.id,
              runId: previous.runId,
              messageSeq: previous.messageSeq,
              contextSeq: previous.contextSeq,
              message: previous.message,
            };
          }
          const message: AgentNotification = {
            role: "notification",
            kind: "session-notice",
            source: { kind: "external" },
            replyTo: questionId,
            content,
            timestamp: Date.now(),
          };
          return this.facts.recordDisplayNotice(recipientScope, recipientSessionId, message, noticeId);
        });
        if (!replayed) {
          await this.runtime.questionsChanged(recipientScope, recipientSessionId);
          this.emitChange(recipientScope, recipientSessionId);
        }
        return {
          notice,
          pendingQuestions: await this.facts.pendingQuestions(recipientScope, recipientSessionId),
        };
      },
      findSettlementNotice: async (recipientScope, noticeId, questionId) => {
        const previous = await this.facts.receipt(recipientScope, noticeId);
        if (
          !previous ||
          previous.message.role !== "notification" ||
          previous.message.kind !== "session-notice" ||
          previous.message.replyTo !== questionId
        ) {
          return null;
        }
        const question = await this.facts.receipt(recipientScope, questionId);
        return {
          notice: {
            id: previous.id,
            runId: previous.runId,
            messageSeq: previous.messageSeq,
            contextSeq: previous.contextSeq,
            message: previous.message,
          },
          pendingQuestions: await this.facts.pendingQuestions(recipientScope, previous.sessionId),
          originRunId: question?.runId ?? previous.id,
        };
      },
    };
  }
  /** Store once in the human conversation, then deliver to the questioning conversation (reusing the one row when they are the same session). */
  private async answerUserQuestion(scope: Scope, sessionId: string, inputId: string, channel: AgentRunContext, input: AgentNotification, credential: AgentCredential, presentationBinding?: PresentationBinding) {
    const question = await this.facts.userQuestion(scope.domainId,input.replyTo!);
    if (question.scope.hostId !== scope.hostId || question.sessionId !== sessionId)
      throw new RuntimeError(400,"INVALID_REPLY","Question was addressed to another human conversation");
    const source = question.record.message.source as AgentExecutionRef;
    const origin = await this.facts.intent(this.scope(source.session,scope.domainId),source.runId);
    const humanSession: AgentSessionRef = { providerId: channel.agent.providerId, sessionId };
    if (this.sameSession(source.session, humanSession)) {
      const answer: AgentNotification = { ...input, source: { kind: "user" }, respondent: channel.actor, answerId: inputId };
      const presentationInitialPage = presentationBinding?.initialPage && isDirectUserRun(channel, sessionId)
        ? { viewId: presentationBinding.viewId, initialPage: presentationBinding.initialPage }
        : undefined;
      const accepted = await this.accept(humanSession, channel.actor, answer, {
        resultRecipientRunId: source.runId,
        steer: true,
        ...(presentationInitialPage ? { presentationInitialPage } : {}),
        userAnswer: { inputId, question: question.record, channel, originChannel: origin.channel, credential, presentationBinding },
      });
      return {
        input: accepted.input,
        replayed: accepted.replayed,
        pendingQuestions: accepted.pendingQuestions,
        delivery: accepted.delivery ?? {
          messageId: accepted.input.id,
          sessionRef: humanSession,
          runId: question.record.runId,
          delivery: "receipt" as const,
          status: "completed" as const,
        },
      };
    }
    let replayed = false;
    const received = await this.runtime.locked(scope,sessionId,async () => {
      const previous = await this.facts.receipt(scope,inputId);
      if (previous) {
        const message = previous.message as AgentNotification;
        if (previous.sessionId !== sessionId || message.role !== "notification" || message.kind !== "agent-answer" || !("kind" in message.source) || message.source.kind !== "user" || message.replyTo !== input.replyTo || message.content !== input.content || message.selectedOption !== input.selectedOption)
          throw new RuntimeError(409,"IDEMPOTENCY_CONFLICT","Human answer changed");
        replayed = true;
        return previous;
      }
      if (!(await this.facts.pendingQuestions(scope,sessionId)).some(q => q.requestId === input.replyTo))
        throw new RuntimeError(400,"INVALID_REPLY","Question already has a human answer");
      if (input.selectedOption !== undefined && !question.record.message.options?.[input.selectedOption])
        throw new RuntimeError(400,"INVALID_REPLY","Selected option is outside the question");
      const row = await this.facts.receive(scope,sessionId,{...input,source:{kind:"user"},respondent:channel.actor},{id:inputId,outputRunId:question.record.runId});
      if (isHumanPageActionInput(input)) {
        this.refreshPresentationView(scope.domainId, humanSession, channel, presentationBinding);
      }
      return row;
    });
    await this.runtime.questionsChanged(scope,sessionId);
    this.emitChange(scope,sessionId);
    // Existing transport credentials are scoped to this live delivery; no executor key or new credential store.
    this.remember(origin.channel,credential);
    await this.deliver(source.session,channel.actor,{...received.message as AgentNotification,answerId:received.id},{
      resultRecipientRunId: source.runId,
      steer:true,
    });
    return {input:received,replayed,pendingQuestions:await this.facts.pendingQuestions(scope,sessionId),
      delivery:{messageId:received.id,sessionRef:humanSession,runId:question.record.runId,delivery:"receipt" as const,status:"completed" as const}};
  }
  async prepare(intent: AgentRunIntent) {
    const scope = this.scope(intent.session, intent.channel.actor.domainId);
    const presentationBinding = this.resolvePresentationBinding(intent);
    let hostPrepared = false;
    try {
      if ((await this.facts.intent(scope, intent.id)).cancelled) return;
      const input = (await this.facts.pending(scope, intent.session.sessionId)).find(row => row.id === intent.inputId)!.message as AgentInput;
      const parent = intent.channel.requestedBy;
      const preview = intent.channel.authority.executionKind === "preview";
      const parentAccount = parent ? (await this.facts.intent(this.scope(parent.session, scope.domainId), parent.runId)).executionUserId ?? null : undefined;
      // The account the intent already holds (its conversation's), else its delegating run's (null being the
      // initiator's own). Only a preview's run is bound to it, delegated or continued, and its provider must keep it: the
      // preview carries its identity and permissions down. A live run's provider is offered it as before and chooses
      // (DataRAG's agents run delegated work as it; Workbench's agents choose from their current configuration), and the
      // run records what it chose. A top-level preview run's provider chooses too.
      const account = intent.executionUserId!==undefined ? intent.executionUserId : parentAccount;
      const bound = preview ? account : undefined;
      const offered = preview ? bound : account ?? null;
      const request: AgentPrepareRequest = { mode: "run",
        ...(offered!==undefined && { executionActor: offered===null ? null : { userId: offered, domainId: scope.domainId } }), language: intent.language, agent: intent.channel.agent, sessionId: intent.session.sessionId, runId: intent.id, actor: intent.channel.actor, inputId: intent.inputId, input, authority: intent.channel.authority, requestedBy: intent.channel.requestedBy, root: intent.channel.root, userRecipient: intent.channel.userRecipient ?? null, context: intent.context, presentationBinding, ...(intent.delegationGrant ? { delegationGrant: intent.delegationGrant } : {}) };
      const queuedAt = performance.now();
      let providerStarted: number | null = null;
      const preparation = await this.runtime.preparations.run(async () => {
        if ((await this.facts.intent(scope, intent.id)).cancelled) return null;
        providerStarted = performance.now();
        return { prepared: await this.post(this.provider(intent.session.providerId), "/prepare", request, scope.domainId, this.credential(intent.channel)) };
      }).finally(() => runtimeLogger.info("RUN_ADMISSION_PREPARATION " + JSON.stringify({
        runId: intent.id, queueWaitMs: Math.round((providerStarted ?? performance.now()) - queuedAt),
        providerMs: providerStarted === null ? null : Math.round(performance.now() - providerStarted),
      })));
      if (preparation === null) return;
      const { presentationCallback, ...prepared } = runtimeStartRunRequestSchema.parse(preparation.prepared);
      hostPrepared = true;
      if (bound!==undefined && (prepared.executionActor?.userId ?? null)!==bound)
        throw new RuntimeError(403,"EXECUTION_ACCOUNT_CHANGED","A provider cannot change the execution account the run is bound to");
      const authority = prepared.authority ?? intent.channel.authority;
      const inherited = intent.channel.authority;
      if (inherited.executionKind === "preview" && authority.executionKind !== "preview") throw new RuntimeError(403,"PREVIEW_EXECUTION_FORBIDDEN","A provider cannot change preview authority to live");
      if (inherited.classNames.length && (!authority.classNames.length || authority.classNames.some(name => !inherited.classNames.includes(name)))) throw new RuntimeError(403,"SCOPE_EXPANDED","A provider cannot expand the delegated class scope");
      if (inherited.knowledgeSpaceIds?.length && (!authority.knowledgeSpaceIds?.length || authority.knowledgeSpaceIds.some(id => !inherited.knowledgeSpaceIds!.includes(id)))) throw new RuntimeError(403,"SCOPE_EXPANDED","A provider cannot expand the delegated knowledge scope");
      const previous = await this.facts.latestOrNull(scope, intent.session.sessionId, intent.id);
      if (previous && previous.channel.authority.executionKind !== authority.executionKind)
        throw new RuntimeError(403,"CONVERSATION_EXECUTION_KIND_CHANGED","A provider cannot change a conversation's execution identity");
      const channel = { ...intent.channel, authority };
      // The authority the provider settled is the run's own from here on: the intent records it with the execution account,
      // so stopping, queueing and delegating read the identity the run actually has.
      intent.executionUserId = prepared.executionActor?.userId ?? null;
      intent.channel = channel;
      await this.runtime.locked(scope, intent.session.sessionId, async () => {
        const current = await this.facts.intent(scope, intent.id);
        current.executionUserId = intent.executionUserId;
        current.channel = channel;
        await this.facts.update(scope, current);
      });
      const host = this.runtime.options.hosts.find(host => host.id === scope.hostId)!;
      await this.runtime.start(host, scope, intent.session.sessionId, intent.id, intent.id, {
        ...prepared, language: intent.language, input, channel,
        presentationCallback: presentationBinding ? presentationCallback : undefined,
      }, true);
      await this.announce(intent);
    } catch (error) {
      const modelOnly = await this.runtime.locked(scope, intent.session.sessionId, async () => {
        const current = await this.facts.intent(scope, intent.id);
        if (!current.cancelled || current.cancelMode !== "model") return null;
        current.status = "cancelled";
        current.error = null;
        await this.facts.update(scope, current);
        return { next: await this.facts.claimNext(scope, intent.session.sessionId) };
      });
      if (modelOnly) {
        try { await this.notify(scope, intent.id); }
        finally { if (modelOnly.next) this.launch(modelOnly.next); }
        return;
      }
      let failure = safeMessage(error);
      if (hostPrepared) {
        try { await this.callback(intent,"cancel"); }
        catch (closing) { failure += `; host cancellation failed: ${safeMessage(closing)}`; }
      }
      const next = await this.runtime.locked(scope, intent.session.sessionId, async () => {
        const current = await this.facts.intent(scope, intent.id);
        current.status = current.cancelled ? "cancelled" : "failed";
        current.error = failure;
        await this.facts.update(scope, current);
        return this.facts.claimNext(scope, intent.session.sessionId);
      });
      try {
        await this.announce(intent);
        await this.notify(scope,intent.id,true);
      } finally { if (next) this.launch(next); }
      throw error;
    }
  }
  private launch(intent: AgentRunIntent) {
    if (intent.cancelled) return;
    void this.prepare(intent).catch(error => runtimeLogger.error("Agent preparation failed", runtimeDiagnostic(error)));
  }
  /**
   * All inputs share receipt, admission and safe-boundary consumption. Answers, results and messages are ordinary
   * inputs of their conversation: an open or queued run of that conversation consumes them. `resultRecipientRunId`
   * only chooses whose channel a newly started run continues when the conversation has no open run.
   *
   * A conversation has one execution identity, settled by its first run after preparation. A newly started run inherits
   * the latest run intent's identity; only a conversation without runs takes the caller's.
   */
  private async accept(target: AgentSessionRef, actor: AgentRunContext["actor"], input: AgentInput, options: {
    requestedBy?: AgentExecutionRef; resultRecipientRunId?: string; steer?: boolean; external?: ExternalAgentCaller; signal?: AbortSignal;
    presentationInitialPage?: RunInitialPage;
    web?: {runId:string;channel:AgentRunContext;language:string;context:AgentRunIntent["context"];credential:AgentCredential;executionUserId?:string|null;presentationBinding?:PresentationBinding};
    userAnswer?: {inputId:string;question:{id:string;runId:string;message:AgentNotification};channel:AgentRunContext;originChannel:AgentRunContext;credential:AgentCredential;presentationBinding?:PresentationBinding};
  } = {}) {
    const {requestedBy,resultRecipientRunId,steer=false,external,presentationInitialPage,web,userAnswer}=options, scope=this.scope(target,actor.domainId);
    let launch: AgentRunIntent | undefined;
    type Accepted = { delivery: AgentInputDelivery | null; input: MessageRow; replayed: boolean };
    type PendingName = { lookup: AgentNameLookup; credential: AgentCredential };
    const acceptLocked = (
      name?: { lookup: AgentNameLookup; value: string },
    ) => this.runtime.locked(scope, target.sessionId, async (): Promise<Accepted | PendingName> => {
      if(input.role === "notification" && input.kind === "agent-result" && "session" in input.source) {
        const delivered=await this.facts.delivered(scope,target.sessionId,input.source);
        if(delivered) return {input:(await this.facts.receipt(scope,delivered))!,delivery:null,replayed:true};
      }
      if(web) {
        await this.runtime.store.readOpenAdmission(scope,web.runId);
        const original=await this.facts.receipt(scope,web.runId);
        if(original) {
          const message=original.message as AgentInput;
          if(original.sessionId!==target.sessionId || message.role!==input.role || message.content!==input.content || (message.role==="notification" ? message.replyTo : undefined)!==(input.role==="notification" ? input.replyTo : undefined) || (message.role==="notification" ? message.selectedOption : undefined)!==(input.role==="notification" ? input.selectedOption : undefined)) throw new RuntimeError(409,"IDEMPOTENCY_CONFLICT","Input changed");
          if (message.role === "user" && input.role === "user") {
            const references = (value: typeof message) => (value.referencedSkills ?? []).map(({ skill }) => runtimeSkillKey(skill));
            if (!isDeepStrictEqual(references(message), references(input))
              || !isDeepStrictEqual(message.boardEditTarget, input.boardEditTarget))
              throw new RuntimeError(409, "IDEMPOTENCY_CONFLICT", "Input changed");
          }
          const intent=await this.facts.intent(scope,original.runId ?? original.intentId!);
          // A failed provider callback after the run is committed does not revoke its admission.
          if (intent.cancelled || (intent.status === "failed" && !await this.facts.hasRun(scope, intent.id)))
            throw new RuntimeError(409, "RUN_CLOSED", intent.error ?? "Execution intent is closed");
          return {input:original,replayed:true,delivery:{messageId:original.id,sessionRef:target,runId:intent.id,delivery:intent.inputId===original.id?"run":"steer",status:intent.status==="starting"?"starting":"running"}};
        }
      }
      if (userAnswer && input.role === "notification") {
        const previous = await this.facts.receipt(scope, userAnswer.inputId);
        if (previous) {
          const message = previous.message as AgentNotification;
          if (
            previous.sessionId !== target.sessionId
            || message.role !== "notification"
            || message.kind !== "agent-answer"
            || !("kind" in message.source)
            || message.source.kind !== "user"
            || message.replyTo !== input.replyTo
            || message.content !== input.content
            || message.selectedOption !== input.selectedOption
          ) {
            throw new RuntimeError(409, "IDEMPOTENCY_CONFLICT", "Human answer changed");
          }
          return {
            input: previous,
            replayed: true,
            delivery: {
              messageId: previous.id,
              sessionRef: target,
              runId: previous.runId ?? previous.intentId ?? userAnswer.question.runId,
              delivery: "receipt",
              status: "completed",
            },
          };
        }
        if (!(await this.facts.pendingQuestions(scope, target.sessionId)).some(q => q.requestId === input.replyTo))
          throw new RuntimeError(400, "INVALID_REPLY", "Question already has a human answer");
        if (input.selectedOption !== undefined && !userAnswer.question.message.options?.[input.selectedOption])
          throw new RuntimeError(400, "INVALID_REPLY", "Selected option is outside the question");
      }
      if(external) await this.refusePreviewWrite(scope,target.sessionId,external.authority);
      const binding=await this.facts.binding(scope,target.sessionId);
      if(binding.actor.domainId!==actor.domainId) throw new RuntimeError(403,"CROSS_DOMAIN","Cross-domain messages are forbidden");
      if(web && binding.agent.agentId!==web.channel.agent.agentId) throw new RuntimeError(409,"AGENT_CHANGED","Session belongs to another agent");
      const session=await this.runtime.store.session(scope,target.sessionId), waiting=await this.facts.waiting(scope,target.sessionId);
      const queued = Boolean(session.activeRunId || waiting);
      if(queued && input.role==="notification" && input.kind==="agent-message" && !steer) throw new RuntimeError(409,"SESSION_BUSY","Use steer to insert an ordinary message into a running session");
      if(web && input.role==="notification" && input.replyTo && !(await this.facts.pendingQuestions(scope,target.sessionId)).some(question=>question.requestId===input.replyTo)) throw new RuntimeError(400,"INVALID_REPLY","replyTo must identify a pending question for this conversation's user");
      const openRun=session.activeRunId && this.runtime.acceptsInput(scope,session.activeRunId) ? session.activeRunId : null;
      const sameSource = (candidate: AgentRunIntent) => {
        if (web) {
          return Boolean(web.channel.userRecipient) === Boolean(candidate.channel.userRecipient)
            && Boolean(web.channel.requestedBy) === Boolean(candidate.channel.requestedBy)
            && web.channel.actor.domainId === candidate.channel.actor.domainId;
        }
        if (external) {
          return !candidate.channel.userRecipient
            && !candidate.channel.requestedBy
            && external.actor.domainId === candidate.channel.actor.domainId;
        }
        return true;
      };
      let existingRun: string | null = null;
      const startsNewTurn = input.role === "user" && (!!input.referencedSkills?.length || input.boardEditTarget !== undefined);
      for (const candidate of startsNewTurn ? [] : [openRun, waiting]) {
        if (!candidate) continue;
        if (candidate === waiting || web || external) {
          const intent = await this.facts.intent(scope, candidate);
          if (!sameSource(intent)) continue;
          if (candidate === waiting) {
            const { message } = (await this.facts.receipt(scope, intent.inputId))!;
            if (message.role === "user" && (message.referencedSkills?.length || message.boardEditTarget !== undefined)) continue;
          }
        }
        existingRun = candidate;
        break;
      }
      const messageId = web?.runId ?? userAnswer?.inputId;
      const receive = () => this.facts.receive(scope,target.sessionId,input,{mode:!startsNewTurn && (steer || (input.role==="notification" && input.replyTo))?"steer":"followup",...(messageId?{id:messageId}:{}),intentId:existingRun ?? undefined});
      if(existingRun) {
        const received = await receive();
        const presentationSource = web ?? userAnswer;
        if (presentationSource && isHumanPageActionInput(input)) {
          this.refreshPresentationView(scope.domainId, target, presentationSource.channel, presentationSource.presentationBinding);
        }
        const running = existingRun === openRun;
        if(running) await this.runtime.inputReceived(scope,existingRun,received);
        return {input:received,replayed:false,delivery:{messageId:received.id,sessionRef:target,runId:existingRun,delivery:"steer",status:running?"running":"starting"}};
      }
      const latest = await this.facts.latestOrNull(scope,target.sessionId);
      const previous = web ? null : resultRecipientRunId
        ? await this.facts.intent(scope,resultRecipientRunId)
        : latest;
      const sendingRun = input.role === "notification" && input.kind !== "agent-result" && "session" in input.source
        ? await this.facts.intent(this.scope(input.source.session, scope.domainId), input.source.runId)
        : null;
      if (sendingRun?.cancelled || (previous?.cancelled && !requestedBy && !external)) {
        const received = await receive();
        if (userAnswer && isHumanPageActionInput(input)) {
          this.refreshPresentationView(scope.domainId, target, userAnswer.channel, userAnswer.presentationBinding);
        }
        return {input:received,delivery:null,replayed:false};
      }
      const runId=web?.runId ?? randomUUID();
      const requesterRun=requestedBy ? (await this.runtime.store.run(this.scope(requestedBy.session,actor.domainId),requestedBy.runId)).run : null;
      const requester=requesterRun?.channel;
      const isUserAnswer = input.role === "notification" && "kind" in input.source && input.source.kind === "user";
      const baseChannel:AgentRunContext=web?.channel ?? {agent:binding.agent,actor:requestedBy || external || isUserAnswer ? actor : previous!.channel.actor,authority:external?.authority ?? requester?.authority ?? previous!.channel.authority,
        requestedBy:external?null:requestedBy ?? previous!.channel.requestedBy,root:external?{session:target,runId}:requester?.root ?? previous!.channel.root,
        userRecipient:external ? null : requester?.userRecipient ?? (isUserAnswer && previous?.channel.userRecipient ? { ...previous.channel.userRecipient, actor } : previous?.channel.userRecipient ?? null)};
      const channel:AgentRunContext={...baseChannel,authority:{...baseChannel.authority,executionKind:latest?.channel.authority.executionKind ?? baseChannel.authority.executionKind}};
      const language = web?.language ?? external?.language ?? requesterRun?.language ?? previous!.language;
      const executionUserId = web ? web.executionUserId : external ? null : requesterRun ? requesterRun.executionUserId : previous?.executionUserId;
      const delegationGrant = channel.requestedBy ? (binding.delegationGrant ?? previous?.delegationGrant) : undefined;
      let agentName: string | undefined;
      if (channel.requestedBy) {
        const lookup: AgentNameLookup = { agent: channel.agent, actor: channel.actor, domainId: scope.domainId, language, executionUserId, ...(delegationGrant ? { delegationGrant } : {}) };
        if (!name || !isDeepStrictEqual(name.lookup, lookup)) {
          return { lookup, credential: web?.credential ?? external?.credential ?? this.credential(channel) };
        }
        agentName = name.value;
      }
      const received = await receive();
      const intent = await this.facts.reserve(scope,target.sessionId,runId,received.id,channel,{
        language,
        context:resultRecipientRunId ? previous!.context : web?.context ?? binding.context,
        executionUserId,
        queued, agentName,
        ...(delegationGrant ? { delegationGrant } : {}),
    });
      if((web || external) && channel.root.runId===runId)
        this.remember(channel,web?.credential ?? external!.credential);
      if (web && isHumanPageActionInput(input)) {
        this.refreshPresentationView(scope.domainId, target, web.channel, web.presentationBinding);
        this.rememberRunInitialPage(scope.domainId, target, runId, web.channel, web.presentationBinding);
      } else {
        if (userAnswer && isHumanPageActionInput(input)) {
          this.refreshPresentationView(scope.domainId, target, userAnswer.channel, userAnswer.presentationBinding);
        }
        if (presentationInitialPage && isDirectUserRun(channel, target.sessionId)) {
          this.runInitialPages.set(this.presentationRunKey(scope.domainId, target, runId), presentationInitialPage);
        }
      }
      this.retain(intent);
      if(!queued) launch=intent;
      return {input:received,replayed:false,delivery:{messageId:received.id,sessionRef:target,runId,delivery:"run",status:"starting"}};
      });
    const initial = await acceptLocked();
    // The provider may call back into the Runtime. Revalidate the admission after the directory call, before writing input.
    const accepted = "lookup" in initial
      ? await acceptLocked({ lookup: initial.lookup, value: await this.directoryAgentName(initial.lookup, initial.credential, options.signal) })
      : initial;
    if ("lookup" in accepted) throw new RuntimeError(409, "AGENT_CHANGED", "The delegated agent changed while reading its directory");
    if (userAnswer && !accepted.replayed) {
      // Existing transport credentials are scoped to this live delivery; no executor key or new credential store.
      this.remember(userAnswer.originChannel, userAnswer.credential);
    }
    this.emitChange(scope,target.sessionId);
    if(launch) {
      if(web) { await this.prepare(launch);accepted.delivery!.status="running";accepted.input=(await this.facts.receipt(scope,accepted.input.id))!; }
      else this.launch(launch);
    }
    if(input.role==="notification" && input.kind==="agent-answer") await this.runtime.questionsChanged(scope,target.sessionId);
    const {id,runId,messageSeq,contextSeq,message}=accepted.input;
    return {...accepted,input:{id,runId,messageSeq,contextSeq,message},pendingQuestions:await this.facts.pendingQuestions(scope,target.sessionId)};
  }
  async deliver(target: AgentSessionRef, actor: AgentRunContext["actor"], input: AgentNotification, options:{requestedBy?:AgentExecutionRef;resultRecipientRunId?:string;steer?:boolean;external?:ExternalAgentCaller;signal?:AbortSignal;presentationInitialPage?:RunInitialPage}={}) {
    const accepted=await this.accept(target,actor,input,options);
    return {messageId:accepted.input.id,taskId:accepted.delivery?.delivery==="run"?accepted.delivery.runId:null,sessionRef:target};
  }
  /** Called while holding the same session lock as store.finish. No callback is made here. */
  async nextLocked(scope: Scope, run: RuntimeRun): Promise<AgentRunIntent | undefined> {
    if (!run.channel) return;
    const intent = await this.facts.intent(scope, run.id);
    intent.status = run.stopReason === "aborted" ? "cancelled" : run.stopReason === "error" ? "failed" : "completed";
    intent.error = run.errorMessage;
    await this.facts.update(scope, intent);
    const next = await this.facts.claimNext(scope, run.sessionId);
    if (next) return next;
    if (intent.cancelled || run.channel.requestedBy) return;
    const [input] = await this.facts.pending(scope, run.sessionId);
    if (!input) return;
    const followUp = await this.facts.reserve(scope, run.sessionId, randomUUID(), input.id, run.channel, {
      language: intent.language, context: intent.context, executionUserId: run.executionUserId,
    });
    this.retain(followUp);
    return followUp;
  }

  private async settledDelegationLocked(scope: Scope, run: RuntimeRun) {
    const channel = run.channel;
    if (!channel?.requestedBy) return;
    const session = await this.runtime.store.session(scope, run.sessionId);
    if (session.activeRunId || session.latestRunId !== run.id || await this.facts.waiting(scope, run.sessionId)) return;
    const intent = await this.facts.intent(scope, run.id);
    if (intent.cancelled) return;
    const [input] = await this.facts.pending(scope, run.sessionId);
    if (!input) return;
    const binding = await this.facts.binding(scope, run.sessionId);
    if (!isDeepStrictEqual(binding.agent, channel.agent) || !isDeepStrictEqual(intent.channel, channel))
      throw new RuntimeError(409, "AGENT_CHANGED", "The delegated session is bound to another agent or caller");
    const delegationGrant = binding.delegationGrant ?? intent.delegationGrant;
    const lookup: AgentNameLookup = {
      agent: binding.agent, actor: channel.actor, domainId: scope.domainId,
      language: intent.language, executionUserId: run.executionUserId,
      ...(delegationGrant ? { delegationGrant } : {}),
    };
    return { lookup, channel, binding, inputId: input.id, inputIntentId: input.intentId, context: intent.context, delegationGrant };
  }

  async continueDelegationAfterStop(scope: Scope, run: RuntimeRun) {
    const inspect = () => this.settledDelegationLocked(scope, run);
    const candidate = await this.runtime.locked(scope, run.sessionId, inspect);
    if (!candidate) return;
    // The directory can call into this session. Keep the input pending until the same admission can be reserved.
    const agentName = await this.directoryAgentName(candidate.lookup, this.credential(candidate.channel));
    return this.runtime.locked(scope, run.sessionId, async () => {
      const current = await inspect();
      if (!current) return;
      if (!isDeepStrictEqual(current, candidate))
        throw new RuntimeError(409, "AGENT_CHANGED", "The delegated follow-up changed while reading its directory");
      const followUp = await this.facts.reserve(scope, run.sessionId, randomUUID(), current.inputId, current.channel, {
        language: current.lookup.language, context: current.context, executionUserId: current.lookup.executionUserId, agentName,
        ...(current.delegationGrant ? { delegationGrant: current.delegationGrant } : {}),
      });
      this.retain(followUp);
      return followUp;
    });
  }
  async stopped(scope: Scope, run: RuntimeRun, next?: AgentRunIntent) {
    if (!run.channel) return;
    const intent = await this.facts.intent(scope, run.id);
    try {
      await this.callback(intent, "settle");
      await this.notify(scope, run.id);
    } catch (error) {
      intent.error = safeMessage(error); intent.status = "failed";
      await this.facts.update(scope, intent);
      await this.announce(intent);
      await this.notify(scope,run.id);
      throw error;
    } finally { if (next) this.launch(next); }
  }
  private async mapDeliveredFiles(scope: Scope, intent: AgentRunIntent, files: Array<{ id: string; name: string }>) {
    const parent = intent.channel.requestedBy;
    if (!parent) return files;
    return files.length
      ? await this.runtime.linkAgentFiles(this.scope(parent.session, scope.domainId), parent.session.sessionId, scope, intent.session.sessionId, intent.id, files)
      : [];
  }
  private async deliveredFiles(scope: Scope, intent: AgentRunIntent, files: Array<{ id: string; name: string }>) {
    const parent = intent.channel.requestedBy;
    if (!parent) return files;
    if (!files.length) return [];
    const references = await this.runtime.store.artifactReferences(this.scope(parent.session, scope.domainId), parent.session.sessionId, intent.id);
    const bySource = new Map(references.map((reference) => [reference.sourceArtifactId, reference]));
    return files.map((file) => {
      const reference = bySource.get(file.id)!;
      return { id: reference.id, name: file.name, path: reference.path };
    });
  }

  private async deliveryResult(scope: Scope, intent: AgentRunIntent, delivery: { status: "starting" | "running" | "completed" | "failed" | "cancelled"; files: Array<{ id: string; name: string }> }) {
    let content = intent.error ?? delivery.status;
    if (delivery.status === "completed") {
      const reply = await this.runtime.store.finalReply(scope, intent.id);
      content = reply && reply.role === "assistant"
        ? reply.content.filter(part => part.type === "text").map(part => part.text).join("\n")
        : "";
    }
    return { content, files: await this.deliveredFiles(scope, intent, delivery.files) };
  }
  private async notify(scope: Scope, runId: string,preparedFailure=false) {
    const intent = await this.facts.intent(scope, runId);
    await this.announce(intent);
    const parent = intent.channel.requestedBy;
    const missingRun = preparedFailure || ((intent.status === "failed" || intent.status === "cancelled") && intent.cancelMode!=="model" && !await this.facts.hasRun(scope,runId));
    const delivery = missingRun
      ? { status: intent.status, settled: true, files: [] }
      : agentDeliverySchema.parse(await this.callback(intent, "read"));
    if (delivery.status === "running" || delivery.status === "starting" || !delivery.settled) return;
    // A cancelled child still owes its result to the delegating run unless that run was stopped too.
    if (parent && !(await this.facts.intent(this.scope(parent.session, scope.domainId), parent.runId)).cancelled) {
      await this.mapDeliveredFiles(scope, intent, delivery.files);
      const reason = delivery.status !== "completed" && intent.error ? ` (${intent.error})` : "";
      await this.deliver(parent.session, intent.channel.actor, {
        role: "notification", kind: "agent-result", source: { session: intent.session, runId },
        outcome: delivery.status, content: `Task ${runId} ${delivery.status}${reason}. Read its result with the agent tool's read.`, timestamp: Date.now(),
      }, { resultRecipientRunId: parent.runId });
      this.runtime.delegatedRunDelivered(scope, intent.session.sessionId, runId);
    }
    if (delivery.settled) this.release(intent);
  }
  async changed(scope:Scope,runId:string,kind:"delivery"|"quality"|"progress") {
    const intent=await this.facts.intent(scope,runId);
    if(kind==="progress" || intent.status==="starting") { await this.announce(intent);return; }
    await this.notify(scope,runId);
  }
  async prepareSteer(scope: Scope, run: RuntimeRun, row: MessageRow, signal?: AbortSignal) {
    const channel = run.channel!;
    const delegationGrant = channel.requestedBy ? (await this.facts.intent(scope, run.id)).delegationGrant : undefined;
    const prepared = agentSteerPreparationSchema.parse(await this.post(this.provider(channel.agent.providerId), "/prepare", {
      mode: "steer", executionActor: run.executionUserId ? {userId:run.executionUserId,domainId:scope.domainId} : null,
      language: run.language, agent: channel.agent, actor: channel.actor, sessionId: run.sessionId, runId: run.id,
      inputId: row.id, input: row.message, authority: channel.authority, requestedBy: channel.requestedBy,
      root: channel.root, userRecipient: channel.userRecipient ?? null,
      ...(delegationGrant ? { delegationGrant } : {}),
    }, scope.domainId, this.credential(channel), signal));
    return {
      id: row.id,
      message: await this.modelMessage(scope.domainId, row.message, isDirectUserRun(channel, run.sessionId)),
      context: prepared.context ?? null,
    };
  }
  /** Shape model context only; receipt records and host decision inputs remain unchanged. */
  async modelMessage(domainId: string, message: RuntimeMessage, midRound = false): Promise<RuntimeMessage> {
    if (message.role !== "notification") return message;
    let content = message.content;
    if ((message.kind === "agent-answer" || message.kind === "session-notice") && message.replyTo) {
      const question = await this.facts.question(domainId,message.replyTo);
      const label = message.kind === "session-notice" ? "Notice" : "Answer";
      content = `Question:\n${question.content}\n${question.defaultAssumption ? `Default assumption:\n${question.defaultAssumption}\n` : ""}${label}:\n${message.content}`;
    }
    const fact = midRound && message.kind === "agent-result" ? `\n${MID_ROUND_RESULT_NOTIFICATION_FACT}` : "";
    return { role:"user", timestamp:message.timestamp,
      content:`[Agent notification: ${JSON.stringify({kind:message.kind,source:message.source,replyTo:message.replyTo,selectedOption:message.selectedOption,answerId:message.answerId,outcome:message.outcome})}]\n${content}${message.defaultAssumption ? `\nDefault assumption: ${message.defaultAssumption}` : ""}${fact}` };
  }
  /**
   * What ends a wait: anything the runtime has received for this run, whether or not the engine has taken it in yet.
   * An engine that cannot steer takes it only in the next turn, which needs this wait to end first.
   */
  private async waitInterruption(scope: Scope, run: RuntimeRun) {
    const inputs = new Map<string, AgentInput>();
    for (const row of await this.facts.pending(scope, run.sessionId, undefined, run.id))
      inputs.set(row.id, row.message as AgentInput);
    for (const input of this.runtime.inputInFlight(scope, run.id)) inputs.set(input.id, input.message as AgentInput);
    for (const [id, message] of inputs) {
      if (message.role === "notification" && "session" in message.source) {
        const taskId = message.source.runId;
        if (message.kind === "agent-result") return { kind: "agent-result" as const, taskId, outcome: message.outcome! };
        if (message.kind === "agent-question") return { kind: "agent-question" as const, taskId, requestId: id, message: message.content, defaultAssumption: message.defaultAssumption, ...(message.options ? { options: message.options } : {}) };
      }
      if (message.role === "user") return { kind: "user" as const };
    }
    return inputs.size ? { kind: "input" as const } : null;
  }
  private sameSession(left: AgentSessionRef, right: AgentSessionRef) {
    return left.providerId === right.providerId && left.sessionId === right.sessionId;
  }
  private sameExecution(left: AgentExecutionRef, right: AgentExecutionRef) {
    return left.runId === right.runId && this.sameSession(left.session, right.session);
  }
  private async waitForResult(scope: Scope, run: RuntimeRun, entry: { scope: Scope; intent: AgentRunIntent }, source: AgentExecutionRef, signal?: AbortSignal) {
    const parent = entry.intent.channel.requestedBy;
    if (!parent || !this.sameExecution(parent, source)) throw new RuntimeError(403, "FORBIDDEN", "Only the execution that delegated a task can wait for its result");
    let wake: () => void = () => {};
    let changed = new Promise<void>(resolve => { wake = resolve; });
    const unsubscribe = this.subscribe(scope, run.sessionId, () => wake());
    const aborted = new Promise<never>((_resolve, reject) => {
      if (signal?.aborted) reject(signal.reason);
      else signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
    try {
      for (;;) {
        signal?.throwIfAborted();
        const input = await this.waitInterruption(scope, run);
        if (input) return { taskId: entry.intent.id, state: "input-available", input };
        await Promise.race([changed, aborted]);
        changed = new Promise<void>(resolve => { wake = resolve; });
      }
    } finally {
      unsubscribe();
    }
  }
  tool(scope: Scope, run: RuntimeRun): PlatformTool {
    return {
      declaration: channelToolDeclaration(),
      label: "Agent",
      execute: async (call) => {
        const value = await this.execute(scope, run, call.args, call.signal);
        return {
          result: { content: [{ type: "text", text: JSON.stringify(value) }], details: {} },
          isError: false,
        };
      },
    };
  }
  async execute(scope: Scope, run: RuntimeRun | ExternalAgentCaller, raw: unknown, signal?: AbortSignal): Promise<unknown> {
    signal?.throwIfAborted();
    const command = agentChannelCommandSchema.parse(raw);
    const external="kind" in run?run:null;
    const current=external?null:run as RuntimeRun;
    const channel=external?{actor:external.actor,authority:external.authority,root:null,agent:null}:current!.channel;
    if (!channel) throw new RuntimeError(403, "ACTOR_REQUIRED", "The host did not supply an agent caller");
    const source:AgentExecutionRef|undefined=current?{session:{providerId:channel.agent!.providerId,sessionId:current.sessionId},runId:current.id}:undefined;
    const delegationTargets = current?.definition?.delegationTargets;
    const isListedTarget = (ref: AgentRef) => delegationTargets != null
      && delegationTargets.some(target => target.providerId === ref.providerId && target.agentId === ref.agentId);
    const delegatable = (ref: AgentRef) => delegationTargets == null || isListedTarget(ref);
    const refuseUndelegatable = (ref: AgentRef) => {
      if (!delegatable(ref)) throw new RuntimeError(403, "AGENT_NOT_DELEGATABLE", "The target is outside this agent's delegation targets; change the delegation targets in the agent settings");
    };
    if (command.op === "list") {
      const directories = await Promise.all((this.runtime.options.agentProviders ?? []).map(async provider => {
        const listed = delegationTargets == null
          ? undefined
          : [...new Set(delegationTargets.filter(target => target.providerId === provider.id).map(target => target.agentId))];
        if (listed && listed.length === 0) return [];
        const result = agentDirectorySchema.parse(await this.post(provider,"/list",{
          providerId: provider.id, actor: channel.actor,
          executionActor: current?.executionUserId ? { userId: current.executionUserId, domainId: scope.domainId } : null,
          language: run.language,
          ...(listed ? { listedAgentIds: listed } : {}),
        }, scope.domainId, external?.credential ?? this.credential(current!.channel!), signal));
        if (result.agents.some(entry => entry.ref.providerId !== provider.id)) throw new RuntimeError(502,"INVALID_PROVIDER_DIRECTORY","A provider must list only its own agents");
        return result.agents;
      }));
      return { agents: directories.flat().filter(entry => delegatable(entry.ref) && (!command.query || `${entry.name} ${entry.description}`.toLowerCase().includes(command.query.toLowerCase()))) };
    }
    if (command.op === "start") {
      refuseUndelegatable(command.agent);
      const delegationGrant: AgentDelegationGrant | undefined = isListedTarget(command.agent) ? "target-list" : undefined;
      const target = { providerId: command.agent.providerId, sessionId: randomUUID() }, targetScope = this.scope(target, scope.domainId);
      const runId=randomUUID();
      const agentName = await this.directoryAgentName({
        agent: command.agent, actor: channel.actor, domainId: scope.domainId,
        language: run.language, executionUserId: current?.executionUserId,
        ...(delegationGrant ? { delegationGrant } : {}),
      }, external?.credential ?? this.credential(current!.channel!), signal);
      const intent = await this.runtime.locked(targetScope, target.sessionId, () => this.facts.reserve(targetScope, target.sessionId,runId,randomUUID(),
        { agent: command.agent, actor: channel.actor, authority: channel.authority, requestedBy: source ?? null, root: channel.root ?? {session:target,runId}, userRecipient: current?.channel?.userRecipient ?? null },
        { language: run.language,context: command.context, title: command.title, agentName, ...(delegationGrant ? { delegationGrant } : {}), create: { binding: { agent: command.agent, actor: channel.actor, parent: source ?? null, context: command.context, ...(delegationGrant ? { delegationGrant } : {}) },
          input: { role: "notification", kind: "agent-message", source: source ?? {kind:"external"}, content: command.message, timestamp: Date.now() } } }));
      if (external) this.remember(intent.channel,external.credential);
      this.retain(intent);
      await this.announce(intent); this.launch(intent);
      return { taskId: intent.id, sessionRef: target, status: intent.status };
    }
    if (command.op === "send") {
      const own = source?await this.facts.binding(scope,source.session.sessionId):null;
      const target = command.session === "parent" ? own?.parent?.session : command.session;
      const input: AgentNotification = { role: "notification",kind: command.needsInput ? "agent-question" : command.replyTo ? "agent-answer" : "agent-message",source:source ?? {kind:"external"},content: command.message,timestamp: Date.now(),replyTo: command.replyTo,defaultAssumption: command.defaultAssumption, options: command.options };
      if (!target) {
        if (!source || !command.needsInput) throw new RuntimeError(400,"NO_CREATOR","This conversation has no creating session");
        const record = await this.runtime.locked(scope,source.session.sessionId,async () => {
          const row = await this.facts.receive(scope,source.session.sessionId,input,{ outputRunId: source.runId });
          await this.runtime.inputReceived(scope,source.runId,row);
          return row;
        });
        await this.runtime.questionsChanged(scope,source.session.sessionId);
        this.emitChange(scope,source.session.sessionId);
        return { questionId: record.id,taskId: source.runId,recipient: "caller" };
      }
      const binding = await this.facts.binding(this.scope(target,scope.domainId),target.sessionId);
      const child = !!source && binding.parent?.session.providerId === source.session.providerId && binding.parent.session.sessionId === source.session.sessionId;
      const parent = own?.parent?.session.providerId === target.providerId && own.parent.session.sessionId === target.sessionId;
      if (source && !child && !parent) throw new RuntimeError(403,"FORBIDDEN","Messages may only address your creator or a session you created");
      if (command.replyTo) {
        const question = await this.facts.question(scope.domainId,command.replyTo);
        if (!("session" in question.source) || question.source.session.providerId !== target.providerId || question.source.session.sessionId !== target.sessionId) throw new RuntimeError(400,"INVALID_REPLY","The question was sent by another conversation");
      }
      return this.deliver(target,channel.actor,input,{requestedBy:child?source:undefined,steer:command.steer===true || !!command.replyTo,...(external?{external}:{}),...(signal?{signal}:{})});
    }
    const entry = await this.facts.task(scope.domainId,command.taskId);
    if (!entry || (source?!await this.accessible(entry.intent,source.session,scope.domainId):channel.actor.id!==entry.intent.channel.actor.id)) throw new RuntimeError(403, "FORBIDDEN", "Execution is outside your delegation tree");
    if (command.op === "cancel") {
      await this.cancel(entry.scope, entry.intent); return { taskId: command.taskId, accepted: true };
    }
    if (command.op === "wait") {
      if (!current || !source) throw new RuntimeError(403, "ACTOR_REQUIRED", "Only a run in this runtime can wait for a delegated result");
      return this.waitForResult(scope, current, entry, source, signal);
    }
    const intent = entry.intent;
    const questions=await this.facts.questions(entry.scope,{session:intent.session,runId:intent.id});
    if (intent.status === "starting" || ((intent.status === "failed" || intent.status === "cancelled") && intent.cancelMode!=="model" && !await this.facts.hasRun(entry.scope,intent.id))) return { taskId:intent.id,sessionRef:intent.session,status:intent.status,error:intent.error,questions,files:[] };
    const delivery = agentDeliverySchema.parse(await this.callback(intent,"read",signal));
    const result = delivery.settled && delivery.status !== "running" && delivery.status !== "starting"
      ? { ...delivery, ...await this.deliveryResult(entry.scope, intent, delivery) }
      : delivery;
    if (command.view !== "messages") return { taskId:intent.id,sessionRef:intent.session,...result,questions };
    const messages = (await this.runtime.store.messages(entry.scope, intent.session.sessionId)).filter(row => row.runId === intent.id && row.message.role !== "system" && row.messageSeq > (command.cursor ?? 0)).slice(0, command.limit ?? 50);
    return { taskId:intent.id,sessionRef:intent.session,...result,questions,messages,cursor: messages.at(-1)?.messageSeq ?? command.cursor ?? 0 };
  }
  private async accessible(intent: AgentRunIntent, source: AgentSessionRef, domainId: string) {
    return this.sameSession(intent.session, source)
      || this.hasDelegatingSession(intent, domainId, session => this.sameSession(session, source));
  }
  private async hasDelegatingSession(intent: AgentRunIntent, domainId: string, matches: (session: AgentSessionRef) => boolean) {
    let parent = intent.channel.requestedBy;
    while (parent) {
      if (matches(parent.session)) return true;
      parent = (await this.facts.intent(this.scope(parent.session, domainId), parent.runId)).channel.requestedBy;
    }
    return false;
  }
  async stopModel(scope:Scope,runId:string) {
    const intent=await this.facts.intent(scope,runId);
    const { children, next } = await this.runtime.locked(scope,intent.session.sessionId,async()=>{
      const sealed = await this.sealCancellation(scope, runId, "model");
      return {
        children: await this.facts.children(scope.domainId,{session:sealed.intent.session,runId}),
        next: sealed.next,
      };
    });
    const stopped=await Promise.allSettled(children.map(child=>this.cancel(child.scope,child.intent)));
    try { if(await this.facts.hasRun(scope,runId)) await this.runtime.cancel(scope,runId,true); }
    finally {
      try { await this.announce(await this.facts.intent(scope,runId)); }
      finally { if (next) this.launch(next); }
    }
    const failures=stopped.flatMap(result=>result.status==="rejected"?[result.reason]:[]);
    if(failures.length) throw new AggregateError(failures,"Delegated execution cancellation failed");
  }
  private async sealCancellation(scope: Scope, id: string, mode?: "model"): Promise<SealedCancellation> {
    const current = await this.facts.intent(scope, id);
    const wasStarting = current.status === "starting";
    // A terminal run may still be settling at its provider. Only a released one is history.
    const settled = !wasStarting && current.status !== "running"
      && !this.chains.get(this.chainKey(current.channel))?.executions.has(id);
    const cancelHost = !settled && !wasStarting && mode !== "model"
      && (current.status !== "cancelled" || current.cancelMode === "model")
      && await this.facts.hasRun(scope, current.id);
    current.cancelled = true;
    if (!settled) {
      this.dropRunInitialPage(current);
      current.cancelMode = mode;
      await this.facts.closePending(scope, current.session.sessionId, current.id);
      if (wasStarting) current.status = "cancelled";
    }
    await this.facts.update(scope, current);
    const next = wasStarting ? await this.facts.claimNext(scope, current.session.sessionId) : undefined;
    return { scope, intent: current, cancelHost, wasStarting, next };
  }
  async cancel(scope: Scope, intent: AgentRunIntent) {
    const descendants: SealedCancellation[] = [];
    const seal = async (scope: Scope, candidate: AgentRunIntent) => {
      const children = await this.runtime.locked(scope, candidate.session.sessionId, async () => {
        const entry = await this.sealCancellation(scope, candidate.id);
        descendants.push(entry);
        return this.facts.children(scope.domainId, { session: entry.intent.session, runId: entry.intent.id });
      });
      for (const child of children) await seal(child.scope, child.intent);
    };
    await seal(scope, intent);
    await this.cancelSealed(descendants);
  }
  private async cancelSealed(descendants: SealedCancellation[]) {
    const failures: unknown[] = [];
    for (const entry of descendants.reverse()) {
      try { if (entry.cancelHost) await this.callback(entry.intent, "cancel"); }
      catch (error) { failures.push(error); }
      try { if (entry.intent.status === "running") await this.runtime.cancel(entry.scope, entry.intent.id, true); }
      catch (error) { failures.push(error); }
    }
    try {
      for (const entry of descendants) {
        if (entry.wasStarting) await this.notify(entry.scope, entry.intent.id);
        else await this.announce(entry.intent);
      }
    } finally {
      for (const entry of descendants) if (entry.next) this.launch(entry.next);
    }
    if (failures.length) throw new AggregateError(failures,"One or more agent hosts rejected cancellation settlement");
  }
  private async readTaskDelivery(intent: AgentRunIntent, domainId: string) {
    if (intent.status === "starting" || ((intent.status === "failed" || intent.status === "cancelled")
      && intent.cancelMode !== "model" && !await this.facts.hasRun(this.scope(intent.session, domainId), intent.id))) return null;
    return agentDeliverySchema.parse(await this.callback(intent, "read"));
  }
  async process(scope: Scope, sessionId: string, taskId: string) {
    await this.runtime.store.session(scope, sessionId);
    const entry = await this.facts.task(scope.domainId, taskId);
    const hostedParent = (session: AgentSessionRef) => session.sessionId === sessionId
      && (this.runtime.options.agentProviders ?? []).some(provider => provider.id === session.providerId && provider.hostId === scope.hostId);
    if (!entry || !await this.hasDelegatingSession(entry.intent, scope.domainId, hostedParent)) {
      throw new RuntimeError(404, "NOT_FOUND", "Task process not found");
    }
    const { intent } = entry;
    const delivery = await this.readTaskDelivery(intent, scope.domainId);
    if (delivery?.process.mode !== "inline") throw new RuntimeError(404, "NOT_FOUND", "Task process not found");
    return { scope: this.scope(intent.session, scope.domainId), runId: intent.id };
  }
  async tasks(scope: Scope, sessionId: string) {
    await this.runtime.store.session(scope, sessionId);
    const sessions = (this.runtime.options.agentProviders ?? []).filter(provider => provider.hostId === scope.hostId).map(provider => ({ providerId: provider.id,sessionId }));
    const roots = await this.facts.descendants(scope.domainId,sessions);
    const own = (source: AgentExecutionRef) => sessions.some(session => session.providerId === source.session.providerId && session.sessionId === source.session.sessionId);
    const tasks: AgentTask[] = [];
    for (const { intent,rootRunId } of roots) {
      const requestedBy = intent.channel.requestedBy!;
      const agentName = intent.agentName;
      if (!agentName?.trim())
        throw new RuntimeError(500, "DELEGATED_TASK_NAME_MISSING", "Stored delegated task has no display name");
      const delivery = await this.readTaskDelivery(intent, scope.domainId);
      const input = (await this.runtime.store.messages(this.scope(intent.session,scope.domainId),intent.session.sessionId)).find(row => row.id === intent.inputId)!.message;
      tasks.push({ id: intent.id, kind: "agent", root: { sessionId, runId: rootRunId }, requestedBy, parentTaskId: own(requestedBy) ? null : requestedBy.runId,
        title: intent.title ?? (typeof input.content === "string" ? input.content.split("\n")[0] : intent.channel.agent.agentId), status: delivery?.status ?? intent.status, error: intent.error ? { code: "AGENT_EXECUTION_FAILED", message: intent.error } : null,
        createdAt: intent.createdAt, agentRef: intent.channel.agent, agentName, sessionRef: intent.session, runId: intent.id, process: delivery?.process ?? { mode: "none" }, results: delivery?.results ?? [] });
    }
    // Quality checks belong to the host's replies; the host adds them to this projection.
    return { sessionId, tasks, qualityResults: [], preparationFailures: await this.facts.preparationFailures(scope,sessionId), queuedRuns: await this.facts.queuedRuns(scope,sessionId), pendingQuestions: await this.facts.pendingQuestions(scope,sessionId), notifications: (await this.runtime.store.messages(scope, sessionId)).filter(row => row.message.role === "notification") };
  }
}
