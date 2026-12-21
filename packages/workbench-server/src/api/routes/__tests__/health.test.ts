import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { once } from "node:events";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { BuildInfo } from "@ontomato/contracts/health";
import { overrideContentPaths } from "../../../content/layout";
import { createBuildInfoRouter, createHealthRouter } from "../health";
import { requireDeploymentMaintenance } from "../component-packages";

let root: string;
let server: Server;

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "health-build-"));
  overrideContentPaths({
    runtimeRoot: root,
    prompts: [],
    skillsRoot: root,
    knowledgeRoot: root,
    runtimeResources: [],
  });
});

afterEach(async () => {
  if (server) await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  rmSync(root, { recursive: true, force: true });
});

async function start() {
  const app = express();
  app.use("/api/health", createHealthRouter());
  app.use("/api/health/build", (req, _res, next) => {
    Object.assign(req, { userId: req.header("fixture-user") });
    next();
  }, createBuildInfoRouter(requireDeploymentMaintenance));
  app.use((_err: unknown, _req: unknown, res: express.Response, _next: unknown) => { res.sendStatus(403); });
  server = createServer(app).listen(0, "127.0.0.1");
  await once(server, "listening");
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}/api/health`;
}

describe("health and protected build facts", () => {
  it.each([
    { sources: [{ id: "ontoplato", revision: "a".repeat(40) }] },
    { sources: [{ id: "ontomato", revision: "a".repeat(40) }] },
    { sources: [{ id: "ontomato", revision: "a".repeat(40) }, { id: "platform", revision: "b".repeat(40) }] },
  ])("returns the image's exact version and source revisions: %j", async ({ sources }) => {
    const build: BuildInfo = { version: "5.0.0-dev-ci418456-g889fe1c6e27f", sources };
    writeFileSync(join(root, "build-info.json"), JSON.stringify(build));
    const base = await start();
    const publicResponse = await fetch(base);
    expect(publicResponse.status).toBe(200);
    const result = await publicResponse.json();
    expect(result).not.toHaveProperty("build");
    expect(result.status).toBe("ok");
    expect(new Date(result.timestamp).toISOString()).toBe(result.timestamp);
    expect((await fetch(base + "/build")).status).toBe(403);
    expect((await fetch(base + "/build", { headers: { "fixture-user": "member" } })).status).toBe(403);
    expect(await (await fetch(base + "/build", { headers: { "fixture-user": "superAdmin" } })).json()).toEqual({ build });
  });

  it("identifies a local build explicitly without inventing source revisions", async () => {
    const base = await start();
    const response = await fetch(base + "/build", { headers: { "fixture-user": "superAdmin" } });
    expect((await response.json()).build).toEqual({ version: "local-build", sources: [] });
  });
});
