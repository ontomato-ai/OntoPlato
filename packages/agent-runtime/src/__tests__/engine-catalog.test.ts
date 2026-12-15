import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterEach, describe, expect, it } from "vitest";
import { runtimeEngineCatalogSchema } from "@ontomato/contracts/agent-runtime";
import { createCodexPlugin } from "../adapters/codex";
import type { HarnessPlugin } from "../adapters/contract";
import { discoverInstalledHarnesses, loadCompiledHarnesses } from "../adapters/installed";
import { defaultEngineId, HarnessRegistry } from "../adapters/registry";
import { createRuntimeHttp } from "../http";
import type { AgentRuntime } from "../runtime";

function stubPlugin(id: string, displayName: string, installed: boolean): HarnessPlugin {
  return {
    id,
    displayName,
    installed: async () => installed,
    capabilities: {
      version: "stub 1.0.0",
      entries: {
        open: "supported",
        startTurn: "supported",
        messages: "supported",
        interrupt: "supported",
        stopReason: "supported",
        close: "supported",
        steer: "supported",
        platformTools: "supported",
        gatewayModel: "supported",
        skills: "supported",
        usage: "supported",
        optionalDetails: "supported",
      },
    },
    async open() {
      throw new Error("Stub plugin cannot open a session");
    },
  };
}

describe("runtime engine catalog", () => {
  const servers: Server[] = [];

  afterEach(async () => {
    for (const server of servers.splice(0)) {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  });

  it("discovers compiled adapters with the default engine first", async () => {
    const compiled = await loadCompiledHarnesses();
    expect(compiled.map((plugin) => ({ id: plugin.id, displayName: plugin.displayName }))).toEqual([
      { id: "pi", displayName: "PI" },
      { id: "codex", displayName: "Codex" },
    ]);
  });

  it("probes adapters at startup and registers only installed engines", async () => {
    const registry = await discoverInstalledHarnesses([
      stubPlugin("pi", "PI", true),
      stubPlugin("codex", "Codex", false),
      stubPlugin("custom", "Custom Engine", true),
    ]);
    expect(registry.ids()).toEqual(["pi", "custom"]);
    expect(registry.catalog()).toEqual({
      defaultEngine: defaultEngineId,
      engines: [
        { id: "pi", displayName: "PI" },
        { id: "custom", displayName: "Custom Engine" },
      ],
    });
    expect(() => registry.get("codex")).toThrowError(/Execution engine codex is not installed/);
  });

  it("probes whether a plugin's configured program exists on disk", async () => {
    const dir = await mkdtemp(join(tmpdir(), "engine-probe-"));
    try {
      const present = join(dir, "codex");
      await writeFile(present, "#!/bin/sh\n");
      expect(await createCodexPlugin(present).installed()).toBe(true);
      expect(await createCodexPlugin(join(dir, "missing")).installed()).toBe(false);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("serves the registered engine catalog over GET /v1/engines with host auth", async () => {
    const registry = new HarnessRegistry([
      stubPlugin("pi", "PI", true),
      stubPlugin("codex", "Codex", true),
    ]);
    const app = createRuntimeHttp({
      options: {
        hosts: [{ id: "workbench", token: "secret-token", providers: [] }],
        engineRegistry: registry,
      },
    } as unknown as AgentRuntime);
    const server = createServer(app);
    servers.push(server);
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    const unauthenticated = await fetch(`${base}/v1/engines`);
    expect(unauthenticated.status).toBe(401);

    const response = await fetch(`${base}/v1/engines`, {
      headers: {
        authorization: "Bearer secret-token",
        "x-correlation-id": "engine-catalog-test",
      },
    });
    expect(response.status).toBe(200);
    expect(runtimeEngineCatalogSchema.parse(await response.json())).toEqual({
      defaultEngine: "pi",
      engines: [
        { id: "pi", displayName: "PI" },
        { id: "codex", displayName: "Codex" },
      ],
    });
  });

  it("loads only the default export of each adapter directory and rejects missing default exports", async () => {
    const dir = await mkdtemp(join(tmpdir(), "engine-default-export-"));
    try {
      const validDir = join(dir, "alpha");
      await mkdir(validDir, { recursive: true });
      await writeFile(
        join(validDir, "index.ts"),
        `export const namedStub = { id: "named", displayName: "Named", installed: async () => true, open: async () => { throw new Error("unused"); } };
export default { id: "alpha", displayName: "Alpha", installed: async () => true, open: async () => { throw new Error("unused"); } };
`,
      );
      const loaded = await loadCompiledHarnesses(pathToFileURL(`${dir}/`));
      expect(loaded.map((plugin) => ({ id: plugin.id, displayName: plugin.displayName }))).toEqual([
        { id: "alpha", displayName: "Alpha" },
      ]);

      const invalidDir = join(dir, "broken");
      await mkdir(invalidDir, { recursive: true });
      await writeFile(
        join(invalidDir, "index.ts"),
        `export const onlyNamed = { id: "broken", displayName: "Broken", installed: async () => true, open: async () => { throw new Error("unused"); } };\n`,
      );
      await expect(loadCompiledHarnesses(pathToFileURL(`${dir}/`))).rejects.toThrowError(
        /Adapter broken must default-export a HarnessPlugin/,
      );
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });
});
