import { afterEach, expect, it, vi } from "vitest";
import { RuntimeClient } from "../agent-runtime/client";

vi.mock("../../config/environment", () => ({ environment: { agentRuntime: () => ({ url: "http://runtime.example.com", token: "test-token" }) } }));
vi.mock("../../logging/logger", () => ({ createLogger: () => ({ downstream: vi.fn() }) }));
afterEach(() => { vi.unstubAllGlobals(); });

it("recovers a transient status read without issuing another admission", async () => {
  const fetcher = vi.fn().mockRejectedValueOnce(new TypeError("Connection closed"))
    .mockResolvedValueOnce(Response.json({ error: { code: "BUSY" } }, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ status: "running" }));
  vi.stubGlobal("fetch", fetcher);
  await expect(new RuntimeClient("domain").request("/v1/runs/run/status")).resolves.toEqual({ status: "running" });
  expect(fetcher.mock.calls.every(([, options]) => options.method === "GET")).toBe(true);
});

it.each([401, 403, 404, 500])("preserves a non-transient HTTP %i read refusal", async status => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ error: { code: "REFUSED" } }, { status }));
  vi.stubGlobal("fetch", fetcher);
  await expect(new RuntimeClient("domain").request("/v1/runs/run/status")).rejects.toMatchObject({ status, code: "REFUSED" });
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it("does not retry a write after an HTTP dependency failure", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ error: { code: "UNAVAILABLE" } }, { status: 503 }));
  vi.stubGlobal("fetch", fetcher);
  await expect(new RuntimeClient("domain").request("/v1/runs", "POST", {}, "same-key")).rejects.toMatchObject({ status: 503 });
  expect(fetcher).toHaveBeenCalledTimes(1);
});
