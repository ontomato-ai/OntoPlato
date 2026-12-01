import { readFileSync } from "node:fs";
import { afterEach, expect, it, vi } from "vitest";
import { builtinApplicationSchema } from "@ontomato/contracts/platform-identity";
vi.mock("@ontomato/workbench-server/services/admin/user-resource-cleanup", () => ({ cleanupDeletedUsers: vi.fn() }));
vi.mock("@ontomato/workbench-server/services/admin/platform-event-cursor", () => ({ platformEventCursor: {} }));
vi.mock("@ontomato/workbench-server/logging/logger", () => ({ createLogger: () => ({ warn: vi.fn(), error: vi.fn() }) }));
vi.mock("node:timers/promises", () => ({ setTimeout: (ms: number) => new Promise((resolve) => setTimeout(resolve, ms)) }));
import { ApplicationCatalogClient, registerWorkbenchApplications } from "@ontomato/workbench-server/services/applications/register";
import { workbenchApplications } from "@ontomato/workbench-server/services/applications/builtins";

const declaration = workbenchApplications;
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
it("retries Java startup with backoff then completes registration", async () => {
  vi.useFakeTimers();
  const register = vi.fn().mockRejectedValueOnce(new Error("offline")).mockRejectedValueOnce(new Error("starting")).mockResolvedValue(undefined);
  const result = registerWorkbenchApplications({ register }, declaration);
  await vi.advanceTimersByTimeAsync(1500);
  await result;
  expect(register).toHaveBeenCalledTimes(3);
});
it("fails startup after the finite total registration deadline", async () => {
  vi.useFakeTimers();
  const register = vi.fn().mockRejectedValue(new Error("offline"));
  const failed = expect(registerWorkbenchApplications({ register }, declaration, 2000)).rejects.toThrow("timed out");
  await vi.advanceTimersByTimeAsync(2000);
  await failed;
  expect(register.mock.calls.every((call) => call[1] <= 2000)).toBe(true);
});
it("uses only service identity for registration and rejects login redirects", async () => {
  const request = vi.fn().mockResolvedValue(new Response(JSON.stringify({ success: true, data: { serviceId: "workbench", applicationIds: declaration.map(app => app.id) } })));
  vi.stubGlobal("fetch", request);
  await new ApplicationCatalogClient("http://java.test", "synthetic").register(declaration, 500);
  expect(request).toHaveBeenCalledWith("http://java.test/platform/applications/self/declarations", expect.objectContaining({
    redirect: "error", headers: { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": "synthetic" },
    body: JSON.stringify({ applications: declaration }),
  }));
});

it("disables standalone open for enterprise permissions built-in and leaves data-governance unchanged", () => {
  const readApp = (name: string) => builtinApplicationSchema.parse(JSON.parse(
    readFileSync(new URL(`../../../data-engine-enterprise/src/main/resources/applications/${name}.json`, import.meta.url), "utf8"),
  ));
  expect(readApp("permissions").allowStandalone).toBe(false);
  expect(readApp("data-governance").allowStandalone).toBeUndefined();
});
