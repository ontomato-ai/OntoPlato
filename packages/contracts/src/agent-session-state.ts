import { z } from "zod";
import type { RuntimeJsonValue } from "./agent-runtime-values";

export const AGENT_SESSION_STATE_PATH = "/api/agent-session-state";
/** UTF-8 bytes of the serialized value; a page keeps conversation state here, not assets. */
export const AGENT_SESSION_STATE_MAX_BYTES = 256 * 1024;

export const agentSessionStateRevisionSchema = z.string().uuid();
/** Request and response bodies are parsed JSON, so any defined value is already a JSON value. */
const jsonValueSchema = z.custom<RuntimeJsonValue>(value => value !== undefined, "Expected a JSON value");

/**
 * A read returns the current value and revision; `revision` is null only while this application has never
 * written state for the session. A write sends the new value with the revision it replaces (null creates it).
 */
export const agentSessionStateSchema = z.object({
  value: jsonValueSchema,
  revision: agentSessionStateRevisionSchema.nullable(),
}).strict();
export type AgentSessionState = z.infer<typeof agentSessionStateSchema>;

export const agentSessionStateWrittenSchema = z.object({ revision: agentSessionStateRevisionSchema }).strict();

export interface AgentSessionStateClient {
  /** Reads this application's state for one of the reader's conversations. */
  read(sessionId: string): Promise<AgentSessionState>;
  /**
   * Replaces the state when `revision` still matches. Pass `null` only to create the first state.
   * A conflict rejects with status 412 and code `SESSION_STATE_CONFLICT`: read again, reapply, and retry.
   */
  write(sessionId: string, value: RuntimeJsonValue, options: { revision: string | null }): Promise<{ revision: string }>;
}
