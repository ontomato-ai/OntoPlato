import { describe, expect, it, vi } from "vitest";
import { createAgentSessionStateClient } from "../agent-session-state";

const session = "20000000-0000-4000-8000-000000000002";
const revision = "10000000-0000-4000-8000-000000000001";
const use = { applicationId: "app-a", useId: "main" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("agent session state", () => {
  it("addresses the conversation under the admitted entry and sends the expected revision with the value", async () => {
    const request = vi.fn(async (_path: string, init: RequestInit) => init.method === "PUT" ? json({ revision }) : json({ value: null, revision: null }));
    const state = createAgentSessionStateClient(use, { request }, () => "alice");
    expect(await state.read(session)).toEqual({ value: null, revision: null });
    expect(await state.write(session, { draft: "d1" }, { revision: null })).toEqual({ revision });
    expect(request.mock.calls[0][0]).toBe(`/agent-session-state/app-a/${session}?use=main`);
    expect(JSON.parse(request.mock.calls[1][1].body as string)).toEqual({ value: { draft: "d1" }, revision: null });
  });
  it("surfaces the server's status and code and stops after the reader changes", async () => {
    let identity = "alice";
    const request = vi.fn(async () => json({ error: { code: "SESSION_STATE_CONFLICT", message: "Changed" } }, 412));
    const state = createAgentSessionStateClient(use, { request }, () => identity);
    await expect(state.write(session, 1, { revision })).rejects.toMatchObject({ status: 412, code: "SESSION_STATE_CONFLICT" });
    identity = "bob";
    await expect(state.read(session)).rejects.toMatchObject({ code: "SESSION_STATE_CONTEXT_CHANGED" });
    expect(request).toHaveBeenCalledTimes(1);
  });
});
