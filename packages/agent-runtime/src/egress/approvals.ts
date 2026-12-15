import { randomUUID } from "node:crypto";
import type {
  AgentExecutionRef,
  AgentInputDelivery,
  AgentNotification,
  AgentPendingQuestion,
  AgentSessionRef,
  AgentUserRecipient,
} from "@ontomato/contracts/agent-channel";
import type { EgressDecisionSource } from "@ontomato/contracts/sandbox-egress";
import { RuntimeError } from "../errors";
import { runtimeLogger, runtimeDiagnostic } from "../logging";
import { canonical, type MessageRow, type Scope } from "../store";
import { egressAskQuestion, egressSettlementNotice } from "./messages";
import type { RuntimeEgressStore } from "./store";

export interface EgressApprovalTarget {
  readonly method: string;
  readonly host: string;
  readonly path: string;
}

export interface EgressApprovalRequest {
  readonly sourceScope: Scope;
  readonly sourceSession: AgentSessionRef;
  readonly sourceRunId: string;
  readonly rootRunId: string;
  readonly recipient: AgentUserRecipient;
  readonly recipientScope: Scope;
  readonly initiatorUserId: string;
  readonly language: string;
  readonly target: EgressApprovalTarget;
  readonly signal?: AbortSignal;
}

export interface EgressApprovalOutcome {
  readonly allowed: boolean;
  readonly decisionSource: EgressDecisionSource;
  readonly approverUserId: string | null;
}

export interface EgressApprovalAnswerResult {
  readonly input: MessageRow;
  readonly replayed: boolean;
  readonly pendingQuestions: AgentPendingQuestion[];
  readonly delivery: AgentInputDelivery;
}

export interface EgressApprovalChannelBridge {
  publishQuestion(params: {
    questionId: string;
    recipientScope: Scope;
    recipientSessionId: string;
    rootRunId: string;
    source: AgentExecutionRef;
    message: string;
    defaultAssumption: string;
    options: NonNullable<AgentNotification["options"]>;
  }): Promise<void>;
  publishSettlementNotice(params: {
    noticeId: string;
    recipientScope: Scope;
    recipientSessionId: string;
    questionId: string;
    content: string;
  }): Promise<{ notice: MessageRow; pendingQuestions: AgentPendingQuestion[] }>;
  findSettlementNotice(
    recipientScope: Scope,
    noticeId: string,
    questionId: string,
  ): Promise<{ notice: MessageRow; pendingQuestions: AgentPendingQuestion[]; originRunId: string } | null>;
}

interface PendingApproval {
  readonly questionId: string;
  readonly recipientKey: string;
  readonly recipientScope: Scope;
  readonly recipientSession: AgentSessionRef;
  readonly originRunId: string;
  readonly initiatorUserId: string;
  readonly language: string;
  readonly target: EgressApprovalTarget;
  settled: boolean;
  timer?: ReturnType<typeof setTimeout>;
  cleanupSignal?: () => void;
  resolve: (outcome: EgressApprovalOutcome) => void;
}

function sessionUserKey(scope: Scope, sessionId: string, initiatorUserId: string): string {
  return canonical([scope.hostId, scope.domainId, sessionId, initiatorUserId]);
}

function sessionPrefixKey(scope: Scope, sessionId: string): string {
  return canonical([scope.hostId, scope.domainId, sessionId]);
}

/**
 * Coordinates interactive human approval prompts for sandbox egress requests and
 * holds strictly in-memory per-session domain allow decisions (never persisted).
 */
export class EgressApprovalCoordinator {
  private readonly sessionAllows = new Map<string, Set<string>>();
  private readonly pending = new Map<string, PendingApproval>();

  constructor(
    private readonly egressStore: RuntimeEgressStore,
    private readonly bridge: EgressApprovalChannelBridge,
    private readonly timeoutSeconds: number,
  ) {}

  isSessionAllowed(recipientScope: Scope, recipientSessionId: string, initiatorUserId: string, host: string): boolean {
    const allowed = this.sessionAllows.get(sessionUserKey(recipientScope, recipientSessionId, initiatorUserId));
    return allowed?.has(host) ?? false;
  }

  private grantSessionAllow(recipientScope: Scope, recipientSessionId: string, initiatorUserId: string, host: string): void {
    const key = sessionUserKey(recipientScope, recipientSessionId, initiatorUserId);
    let set = this.sessionAllows.get(key);
    if (!set) {
      set = new Set();
      this.sessionAllows.set(key, set);
    }
    set.add(host);
  }

  async requestApproval(request: EgressApprovalRequest): Promise<EgressApprovalOutcome> {
    const { recipient, recipientScope, initiatorUserId, target, language, signal } = request;
    const recipientSessionId = recipient.session.sessionId;
    if (this.isSessionAllowed(recipientScope, recipientSessionId, initiatorUserId, target.host)) {
      return {
        allowed: true,
        decisionSource: "user_approved_session",
        approverUserId: initiatorUserId,
      };
    }
    if (signal?.aborted) {
      return { allowed: false, decisionSource: "approval_cancelled", approverUserId: null };
    }

    const questionId = randomUUID();
    const prompt = egressAskQuestion(language, target);
    await this.egressStore.registerPendingQuestion({
      questionId,
      hostId: recipientScope.hostId,
      domainId: recipientScope.domainId,
      sessionId: recipientSessionId,
      method: target.method,
      host: target.host,
      path: target.path,
      language,
    });
    try {
      await this.bridge.publishQuestion({
        questionId,
        recipientScope,
        recipientSessionId,
        rootRunId: request.rootRunId,
        source: { session: request.sourceSession, runId: request.sourceRunId },
        message: prompt.message,
        defaultAssumption: prompt.defaultAssumption,
        options: prompt.options,
      });
    } catch (error) {
      await this.egressStore.clearPendingQuestion(questionId).catch(() => {});
      throw error;
    }

    return new Promise<EgressApprovalOutcome>((resolve) => {
      const entry: PendingApproval = {
        questionId,
        recipientKey: sessionUserKey(recipientScope, recipientSessionId, initiatorUserId),
        recipientScope,
        recipientSession: recipient.session,
        originRunId: request.rootRunId,
        initiatorUserId,
        language,
        target,
        settled: false,
        resolve,
      };
      this.pending.set(questionId, entry);

      const finishWithoutAnswer = (decisionSource: "approval_timeout" | "approval_cancelled") => {
        if (entry.settled) return;
        entry.settled = true;
        this.detach(entry);
        void this.settleNoticeAndClear(entry, randomUUID(), "cancelled_or_timeout")
          .catch((error) => runtimeLogger.warn("Failed to record egress approval timeout notice", runtimeDiagnostic(error)))
          .finally(() => {
            entry.resolve({ allowed: false, decisionSource, approverUserId: null });
          });
      };

      entry.timer = setTimeout(() => {
        finishWithoutAnswer("approval_timeout");
      }, this.timeoutSeconds * 1000);
      entry.timer.unref();

      if (signal) {
        const onAbort = () => finishWithoutAnswer("approval_cancelled");
        if (signal.aborted) {
          onAbort();
          return;
        }
        signal.addEventListener("abort", onAbort, { once: true });
        entry.cleanupSignal = () => signal.removeEventListener("abort", onAbort);
      }
    });
  }

  /**
   * Intercepts human replies to live sandbox egress approval questions without waking or steering a run.
   * Returns null if `questionId` is not an egress approval question handled by this coordinator.
   */
  async tryHandleUserAnswer(params: {
    scope: Scope;
    sessionId: string;
    inputId: string;
    questionId: string;
    selectedOption: number | undefined;
    respondentUserId: string | null;
    sessionRef: AgentSessionRef;
  }): Promise<EgressApprovalAnswerResult | null> {
    const entry = this.pending.get(params.questionId);
    if (!entry) {
      const replayed = await this.bridge.findSettlementNotice(params.scope, params.inputId, params.questionId);
      if (!replayed) return null;
      return {
        input: replayed.notice,
        replayed: true,
        pendingQuestions: replayed.pendingQuestions,
        delivery: {
          messageId: replayed.notice.id,
          sessionRef: params.sessionRef,
          runId: replayed.originRunId,
          delivery: "receipt",
          status: "completed",
        },
      };
    }

    if (
      entry.recipientScope.hostId !== params.scope.hostId ||
      entry.recipientScope.domainId !== params.scope.domainId ||
      entry.recipientSession.sessionId !== params.sessionId
    ) {
      throw new RuntimeError(400, "INVALID_REPLY", "Question was addressed to another human conversation");
    }
    if (!params.respondentUserId || params.respondentUserId !== entry.initiatorUserId) {
      throw new RuntimeError(403, "FORBIDDEN", "Only the initiating user may approve or deny this outbound request");
    }
    if (params.selectedOption !== undefined && (params.selectedOption < 0 || params.selectedOption > 2)) {
      throw new RuntimeError(400, "INVALID_REPLY", "Selected option is outside the question");
    }

    entry.settled = true;
    this.detach(entry);

    const outcomeKind =
      params.selectedOption === 1
        ? "approved_once"
        : params.selectedOption === 2
          ? "approved_session"
          : "denied";
    const decisionSource: EgressDecisionSource =
      outcomeKind === "approved_once"
        ? "user_approved_once"
        : outcomeKind === "approved_session"
          ? "user_approved_session"
          : "user_denied";
    const allowed = outcomeKind !== "denied";
    const approverUserId = params.respondentUserId;

    let settled;
    try {
      settled = await this.settleNoticeAndClear(entry, params.inputId, outcomeKind);
    } catch (error) {
      entry.resolve({ allowed: false, decisionSource: "approval_cancelled", approverUserId: null });
      throw error;
    }

    if (outcomeKind === "approved_session") {
      this.grantSessionAllow(entry.recipientScope, entry.recipientSession.sessionId, entry.initiatorUserId, entry.target.host);
    }
    entry.resolve({ allowed, decisionSource, approverUserId });

    if (outcomeKind === "approved_session") {
      this.resolveSiblingPending(entry.recipientKey, entry.target.host, approverUserId);
    }

    return {
      input: settled.notice,
      replayed: false,
      pendingQuestions: settled.pendingQuestions,
      delivery: {
        messageId: settled.notice.id,
        sessionRef: params.sessionRef,
        runId: entry.originRunId,
        delivery: "receipt",
        status: "completed",
      },
    };
  }

  private resolveSiblingPending(recipientKey: string, host: string, approverUserId: string | null): void {
    for (const sibling of [...this.pending.values()]) {
      if (sibling.settled) continue;
      if (sibling.recipientKey !== recipientKey || sibling.target.host !== host) continue;
      sibling.settled = true;
      this.detach(sibling);
      void this.settleNoticeAndClear(sibling, randomUUID(), "approved_session")
        .catch((error) => runtimeLogger.warn("Failed to record sibling egress approval notice", runtimeDiagnostic(error)))
        .finally(() => {
          sibling.resolve({
            allowed: true,
            decisionSource: "user_approved_session",
            approverUserId,
          });
        });
    }
  }

  private detach(entry: PendingApproval): void {
    this.pending.delete(entry.questionId);
    if (entry.timer) {
      clearTimeout(entry.timer);
      entry.timer = undefined;
    }
    entry.cleanupSignal?.();
    entry.cleanupSignal = undefined;
  }

  private async settleNoticeAndClear(
    entry: PendingApproval,
    noticeId: string,
    outcome: "approved_once" | "approved_session" | "denied" | "cancelled_or_timeout",
  ) {
    const content = egressSettlementNotice(entry.language, outcome, entry.target);
    const result = await this.bridge.publishSettlementNotice({
      noticeId,
      recipientScope: entry.recipientScope,
      recipientSessionId: entry.recipientSession.sessionId,
      questionId: entry.questionId,
      content,
    });
    await this.egressStore.clearPendingQuestion(entry.questionId);
    return result;
  }

  clearSession(scope: Scope, sessionId: string): void {
    const targetPrefix = sessionPrefixKey(scope, sessionId);
    for (const key of [...this.sessionAllows.keys()]) {
      const [hostId, domainId, entrySession] = JSON.parse(key) as [string, string, string, string];
      if (canonical([hostId, domainId, entrySession]) === targetPrefix) {
        this.sessionAllows.delete(key);
      }
    }
    for (const entry of [...this.pending.values()]) {
      if (
        entry.recipientScope.hostId !== scope.hostId ||
        entry.recipientScope.domainId !== scope.domainId ||
        entry.recipientSession.sessionId !== sessionId ||
        entry.settled
      ) continue;
      entry.settled = true;
      this.detach(entry);
      void this.egressStore.clearPendingQuestion(entry.questionId).catch(() => {});
      entry.resolve({ allowed: false, decisionSource: "approval_cancelled", approverUserId: null });
    }
  }

  clearDomain(domainId: string): void {
    for (const key of [...this.sessionAllows.keys()]) {
      const [, entryDomain] = JSON.parse(key) as [string, string, string, string];
      if (entryDomain === domainId) this.sessionAllows.delete(key);
    }
    for (const entry of [...this.pending.values()]) {
      if (entry.recipientScope.domainId !== domainId || entry.settled) continue;
      entry.settled = true;
      this.detach(entry);
      void this.egressStore.clearPendingQuestion(entry.questionId).catch(() => {});
      entry.resolve({ allowed: false, decisionSource: "approval_cancelled", approverUserId: null });
    }
  }

  /** Closes any egress questions left pending by a prior runtime crash or restart. */
  async recoverOrphanedQuestions(): Promise<void> {
    const orphans = await this.egressStore.listOrphanedPendingQuestions();
    for (const row of orphans) {
      const content = egressSettlementNotice(row.language, "cancelled_or_timeout", {
        method: row.method,
        host: row.host,
        path: row.path,
      });
      try {
        await this.bridge.publishSettlementNotice({
          noticeId: randomUUID(),
          recipientScope: { hostId: row.hostId, domainId: row.domainId },
          recipientSessionId: row.sessionId,
          questionId: row.questionId,
          content,
        });
      } catch (error) {
        if (!(error instanceof RuntimeError && error.status === 404)) {
          runtimeLogger.warn("Failed to settle orphaned egress approval question", runtimeDiagnostic(error));
        }
      }
      await this.egressStore.clearPendingQuestion(row.questionId);
    }
  }

  close(): void {
    this.sessionAllows.clear();
    for (const entry of [...this.pending.values()]) {
      if (entry.settled) continue;
      entry.settled = true;
      this.detach(entry);
      entry.resolve({ allowed: false, decisionSource: "approval_cancelled", approverUserId: null });
    }
  }
}
