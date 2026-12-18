import {
  AGENT_SESSION_STATE_PATH, agentSessionStateSchema, agentSessionStateWrittenSchema, type AgentSessionStateClient,
} from "@ontomato/contracts/agent-session-state";
import type { PanelUseRef } from "@ontomato/contracts/panel-agent";
import type { PlatformRequests } from "./platform-objects";
import { usePanelContext } from "./context";
import { currentAuthScopeKey } from "./auth-scope";

/** Creates a client bound to one host-admitted application and one authenticated reader. */
export function createAgentSessionStateClient(
  use: PanelUseRef, requests: PlatformRequests, authScope: () => string = currentAuthScopeKey,
): AgentSessionStateClient {
  const identity = authScope();
  const check = () => {
    if (authScope() !== identity) throw Object.assign(new Error("Session state context is no longer active"), { code: "SESSION_STATE_CONTEXT_CHANGED" });
  };
  const request = async (sessionId: string, init: RequestInit = {}) => {
    check();
    const path = `${AGENT_SESSION_STATE_PATH.replace(/^\/api/, "")}/${encodeURIComponent(use.applicationId)}/${encodeURIComponent(sessionId)}`;
    const response = await requests.request(`${path}?${new URLSearchParams({ use: use.useId })}`, init, "");
    check();
    const body = await response.json().catch(() => ({}));
    if (!response.ok)
      throw Object.assign(new Error(body.error?.message ?? "Session state request failed"), { status: response.status, code: body.error?.code });
    return body;
  };
  return {
    async read(sessionId) {
      return agentSessionStateSchema.parse(await request(sessionId));
    },
    async write(sessionId, value, { revision }) {
      const body = JSON.stringify({ value, revision });
      return agentSessionStateWrittenSchema.parse(await request(sessionId, { method: "PUT", headers: { "Content-Type": "application/json" }, body }));
    },
  };
}

/**
 * State this application keeps for one of the reader's conversations. It is deleted with the conversation.
 * Only the host's registered application placement has it; previews and shared links do not.
 */
export function useAgentSessionState(): AgentSessionStateClient {
  const state = usePanelContext().agentSessionState;
  if (!state) throw new Error("Session state requires a registered application; previews and shared links cannot use it");
  return state;
}
