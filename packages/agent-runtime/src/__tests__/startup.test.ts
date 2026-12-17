import { afterEach, expect, it, vi } from "vitest";

const { startAgentRuntime } = await import("../../../../apps/agent-runtime/src/application.js");
const { databaseUrl } = await import("../../../../apps/agent-runtime/src/database.js");

afterEach(() => {
  vi.unstubAllEnvs();
});

it.each(["AGENT_RUNTIME_HOSTS"])(
  "does not quote private config when %s contains invalid JSON",
  async (name) => {
    vi.stubEnv(name, "SENSITIVE");

    let caught: unknown;
    try {
      await startAgentRuntime(() => {
        throw new Error("Unexpected sandbox initialization");
      });
    } catch (error) {
      caught = error;
    }
    if (!(caught instanceof Error)) {
      throw new Error("Expected startAgentRuntime to reject with an Error");
    }
    expect(caught.message).toContain(`Invalid JSON in ${name}`);
    expect(caught.message).not.toContain("SENSITIVE");
    expect(caught.stack).toEqual(expect.any(String));
    expect(caught.stack).not.toContain("SENSITIVE");
  },
);

it("encodes deployment PostgreSQL credentials without making Compose construct a URI", () => {
  const url = new URL(databaseUrl({
    POSTGRES_HOST: "127.0.0.1", POSTGRES_PORT: "5432",
    POSTGRES_USER: "user%40", POSTGRES_PASSWORD: "pass%:@/ #?",
    AGENT_RUNTIME_DATABASE: "runtime-db",
  }));
  expect(decodeURIComponent(url.username)).toBe("user%40");
  expect(decodeURIComponent(url.password)).toBe("pass%:@/ #?");
  expect(url.pathname).toBe("/runtime-db");
});

it("fails fast on startup when SANDBOX_EGRESS_POLICY is invalid JSON or schema", async () => {
  vi.stubEnv("AGENT_RUNTIME_HOSTS", JSON.stringify([{ id: "workbench", token: "tok", providers: [] }]));
  vi.stubEnv("SANDBOX_EGRESS_POLICY", "{invalid-json");
  await expect(
    startAgentRuntime(() => {
      throw new Error("Unexpected sandbox initialization");
    }),
  ).rejects.toThrow("Invalid SANDBOX_EGRESS_POLICY JSON");

  vi.stubEnv("SANDBOX_EGRESS_POLICY", JSON.stringify({ rules: [{ domain: "*", action: "allow" }] }));
  await expect(
    startAgentRuntime(() => {
      throw new Error("Unexpected sandbox initialization");
    }),
  ).rejects.toThrow("Invalid SANDBOX_EGRESS_POLICY configuration");
});

it("claims the PostgreSQL runtime-owner lock via store.initialize() before discovering external engine plugins", async () => {
  const { RuntimeStore } = await import("../store");
  const installedModule = await import("../adapters/installed");
  const order: string[] = [];

  vi.stubEnv(
    "AGENT_RUNTIME_HOSTS",
    JSON.stringify([{ id: "workbench", token: "tok", providers: ["platform"], enginePlugins: true }]),
  );
  vi.stubEnv("AGENT_RUNTIME_DATABASE_URL", "postgres://user:pass@127.0.0.1:5432/test");

  const initSpy = vi.spyOn(RuntimeStore.prototype, "initialize").mockImplementation(async () => {
    order.push("store.initialize");
    throw new Error("stop-after-lock");
  });
  const closeSpy = vi.spyOn(RuntimeStore.prototype, "close").mockImplementation(async () => {
    order.push("store.close");
  });
  const discoverSpy = vi.spyOn(installedModule, "discoverHarnessesWithPlugins").mockImplementation(async () => {
    order.push("discoverHarnessesWithPlugins");
    throw new Error("should-not-run-before-lock");
  });

  try {
    await expect(
      startAgentRuntime(() => {
        throw new Error("Unexpected sandbox initialization");
      }),
    ).rejects.toThrow("stop-after-lock");
    expect(order).toEqual(["store.initialize", "store.close"]);
    expect(discoverSpy).not.toHaveBeenCalled();
  } finally {
    initSpy.mockRestore();
    closeSpy.mockRestore();
    discoverSpy.mockRestore();
  }
});
