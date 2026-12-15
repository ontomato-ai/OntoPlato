import { getOutputLanguageInstruction, resolveLocale } from "../../i18n";
import { randomUUID } from "node:crypto";
import { codeLimitsSchema, codeExecutionVirtualAddressSpaceBytes } from "@ontomato/contracts/agent-runtime-code";
import type {
  RuntimeRunMessages,
  RuntimeStartRunRequest,
  RuntimeRunSnapshot,
} from "@ontomato/contracts/agent-runtime";
import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { getQueryTimeoutMs } from "../../config/query-settings";
import { getLogContext } from "../../logging/log-context";
import {
  getPostgresPool,
  qualifiedTable as table,
} from "../../infrastructure/postgres";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
export type { AssistantCredentials } from "../../utils/assistant-credentials";

/** Guidance for runs that carry the page operation skill. */
const PAGE_CONTROL_RULE = [
  "Page operations:",
  "Use the page operator skill for discovery and reading. Its client is read-only. A page description lists what the page supports, not which tools are available to this run.",
  "For a requested change to saved data, use the relevant authorized skill command when available. For live page interactions, follow the tools supplied to this run and their receipts.",
].join("\n");
/** A run's definition; the agent's reasoning level travels with its model for the runtime to send through the gateway. */
export function runDefinition(
  systemPrompt: string,
  { modelId, reasoningLevel }: ModelSelection,
  skills: RuntimeStartRunRequest["definition"]["skills"],
  locale?: string,
  externalMcp: RuntimeStartRunRequest["definition"]["externalMcp"] = [],
  /** The run carries the page operation skill. */
  pageControl = false,
): RuntimeStartRunRequest["definition"] {
  return {
    systemPrompt: [systemPrompt, pageControl ? PAGE_CONTROL_RULE : "", getOutputLanguageInstruction(resolveLocale(locale))]
      .filter(Boolean).join("\n\n"),
    modelId,
    ...(reasoningLevel !== undefined && { reasoningLevel }),
    skills,
    externalMcp,
    sandbox: {
      limits: codeLimitsSchema.parse({
        memoryBytes: codeExecutionVirtualAddressSpaceBytes,
        wallTimeMs: getQueryTimeoutMs(),
        cpuSeconds: Math.ceil(getQueryTimeoutMs() / 1000),
      }),
    },
  };
}
export function messageText(m: { content: unknown }): string {
  return typeof m.content === "string"
    ? m.content
    : Array.isArray(m.content)
      ? m.content
          .filter((p) => p?.type === "text")
          .map((p) => p.text)
          .join("\n")
      : "";
}
/** The text of the run's first user message, the question the run answers; empty when the run has none. */
export function questionText(messages: RuntimeRunMessages[number]["messages"]) {
  const question = messages.find((m) => m.message.role === "user");
  return question ? messageText(question.message) : "";
}
/** The text of the message the runtime named as the run's answer; empty when the run has none. */
export function answerText(s: Pick<RuntimeRunSnapshot, "messages"> & { run: { answerMessageId: string | null } }) {
  const answer = s.messages.find((m) => m.id === s.run.answerMessageId);
  return answer ? messageText(answer.message) : "";
}
const WAIT_STEP_MS = 30_000;
/**
 * Waits for the runtime to report the stop, by repeated bounded waits rather than polling. Returns the stopped
 * view, or the last view once the deadline passes.
 */
export async function waitUntilStopped(
  client: RuntimeClient,
  id: string,
  options: { deadline?: number; signal?: AbortSignal } = {},
) {
  for (;;) {
    options.signal?.throwIfAborted();
    const left = options.deadline === undefined ? WAIT_STEP_MS : Math.min(WAIT_STEP_MS, options.deadline - Date.now());
    const view = await client.waitStopped(id, left, options.signal);
    if (view.status === "stopped" || (options.deadline !== undefined && Date.now() >= options.deadline)) return view;
  }
}
export async function waitForRun(
  client: RuntimeClient,
  id: string,
  signal?: AbortSignal,
) {
  try {
    await waitUntilStopped(client, id, { signal });
    return await client.run(id);
  } catch (error) {
    if (signal?.aborted) await client.cancel(id);
    throw error;
  }
}
/** Auxiliary model consumers use ordinary sessions and retain only their ownership reference. */
interface AuxiliaryInput {
  systemPrompt: string;
  message: string;
  signal?: AbortSignal;
  domainId?: string;
  userId?: string;
  credentials?: AssistantCredentials;
}
export async function startAuxiliary(input: AuxiliaryInput) {
  const ctx = getLogContext(),
    domainId = input.domainId ?? ctx?.domainId;
  if (!domainId || !(input.userId ?? ctx?.userId))
    throw new HttpError(
      400,
      "Verified user and domain are required for an auxiliary run",
    );
  const credentials = input.credentials ?? {
      token: ctx?.token,
      apiKey: ctx?.apiKey,
    },
    client = new RuntimeClient(domainId),
    sessionId = randomUUID(),
    runId = randomUUID();
  await getPostgresPool().query(
    `INSERT INTO ${table("assistant_auxiliary_sessions")} (id,domain_id,owner_id,parent_session_id) VALUES($1,$2,$3,$4)`,
    [
      sessionId,
      domainId,
      input.userId ?? ctx?.userId ?? "",
      ctx?.turn?.threadId ?? null,
    ],
  );
  await client.createSession(sessionId);
  await client.start(sessionId, runId, {
    language: resolveLocale(credentials.locale),
    input: { role: "user", content: input.message, timestamp: Date.now() },
    definition: runDefinition(
      input.systemPrompt,
      { modelId: null },
      [],
      credentials.locale,
    ),
  });
  return { client, runId, sessionId };
}
export async function runAuxiliary(input: AuxiliaryInput) {
  const { client, runId } = await startAuxiliary(input);
  const s = await waitForRun(client, runId, input.signal);
  if (s.run.stopReason !== "stop")
    throw new Error(s.run.errorMessage ?? `Model stopped: ${s.run.stopReason}`);
  return answerText(s);
}
