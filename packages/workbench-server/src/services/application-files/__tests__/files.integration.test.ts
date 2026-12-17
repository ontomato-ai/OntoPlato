import { randomUUID } from "node:crypto";
import { once } from "node:events";
import type { Server } from "node:http";
import express from "express";
import pg from "pg";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { APPLICATION_FILES_PATH, APPLICATION_FILE_RESOURCES_PATH } from "@ontomato/contracts/application-files";

const state = vi.hoisted(() => ({ pool: undefined as pg.Pool | undefined, schema: "", sourceAlive: true }));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => state.pool,
  qualifiedTable: (name: string) => `"${state.schema}"."${name}"`,
}));
vi.mock("../../product-panels/java-panel-reads", () => ({
  admitEntryViaJava: async ({ applicationId, useId }: { applicationId: string; useId: string }, credentials: { token: string }) => {
    const [userId, domainId] = credentials.token.split(":");
    return { status: applicationId === "blocked" || useId !== "main" ? "forbidden" : "ready", viewer: { userId, domainId } };
  },
}));
vi.mock("../../assistant/service", () => ({ assistantService: {
  input: async (_session: string, _path: string, owner: { userId: string }) => {
    if (owner.userId !== "alice" || !state.sourceAlive) throw new Error("Source inaccessible");
    return { bytes: Buffer.from("attachment-model"), mediaType: "model/gltf-binary" };
  },
  artifact: async (_session: string, _artifact: string, owner: { userId: string }) => {
    if (owner.userId !== "alice" || !state.sourceAlive) throw new Error("Source inaccessible");
    return { mediaType: "model/gltf-binary" };
  },
  content: async () => Buffer.from("skill-model"),
} }));

const { ensureApplicationFilesSchema } = await import("../../../infrastructure/postgres-migrations/20261215-application-files/schema");
const { applicationFilesRouter, applicationFileResourcesRouter } = await import("../../../api/routes/application-files");
const { errorHandler } = await import("../../../api/middleware/error-handler");
const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");
let server: Server, base: string;
const table = (name: string) => `"${state.schema}"."${name}"`;
beforeAll(async () => {
  state.schema = `app_files_${randomUUID().replaceAll("-", "")}`;
  state.pool = new pg.Pool({ connectionString: database });
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  await ensureApplicationFilesSchema(state.pool);
  const app = express();
  app.use(express.json());
  app.use(APPLICATION_FILE_RESOURCES_PATH, applicationFileResourcesRouter);
  app.use(APPLICATION_FILES_PATH, (req, res, next) => {
    if (!req.header("test-user")) { res.sendStatus(401); return; }
    const userId = req.header("test-user")!, domainId = req.header("test-domain") ?? "domain-a";
    Object.assign(req, { userId, domainId, token: `${userId}:${domainId}`, locale: "en" });
    next();
  }, applicationFilesRouter);
  app.use(errorHandler);
  server = app.listen(0, "127.0.0.1"); await once(server, "listening");
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
});
beforeEach(async () => {
  state.sourceAlive = true;
  vi.unstubAllEnvs();
  await state.pool!.query(`TRUNCATE ${table("application_file_access")},${table("application_files")},${table("application_file_spaces")}`);
});
afterAll(async () => {
  vi.unstubAllEnvs();
  server?.closeAllConnections();
  if (server) await new Promise<void>(resolve => server.close(() => resolve()));
  if (state.pool) { await state.pool.query(`DROP SCHEMA "${state.schema}" CASCADE`); await state.pool.end(); }
});
function request(suffix: string, init: RequestInit = {}, user = "alice", domain = "domain-a", app = "app-a") {
  return fetch(`${base}${APPLICATION_FILES_PATH}/${app}${suffix}${suffix.includes("?") ? "&" : "?"}use=main`, {
    ...init, headers: { "test-user": user, "test-domain": domain, ...init.headers },
  });
}
const write = (path: string, body: string | Buffer = "model", revision?: string) => request(`/files/${path}`, {
  method: "PUT", headers: { "Content-Type": "application/octet-stream", ...(revision ? { "If-Match": `"${revision}"` } : { "If-None-Match": "*" }) },
  body: typeof body === "string" ? body : new Blob([new Uint8Array(body)]),
});
const post = (suffix: string, body: object) => request(suffix, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

it("commits binary models before the entry document, preserves models on JSON-only saves, and rejects stale editors", async () => {
  const binary = Buffer.from([0x67, 0x6c, 0x54, 0x46, 0, 255, 1]);
  expect((await write("scenes/one/models/model.glb", binary)).status).toBe(200);
  const original = await (await write("scenes/one/scene.json", '{"model":"models/model.glb","x":0}')).json();
  const model = await (await request("/stat/scenes/one/models/model.glb")).json();
  const results = await Promise.all([
    write("scenes/one/scene.json", '{"model":"models/model.glb","x":1}', original.revision),
    write("scenes/one/scene.json", '{"model":"models/model.glb","x":2}', original.revision),
  ]);
  expect(results.map(result => result.status).sort()).toEqual([200, 412]);
  expect((await (await results.find(result => result.status === 412)!.json()).error).code).toBe("FILE_REVISION_CONFLICT");
  expect((await (await request("/stat/scenes/one/models/model.glb")).json()).revision).toBe(model.revision);
  const received = await request("/files/scenes/one/models/model.glb");
  expect(Buffer.from(await received.arrayBuffer())).toEqual(binary);
  const document = await request("/files/scenes/one/scene.json");
  const meta = JSON.parse(decodeURIComponent(document.headers.get("X-File-Metadata")!));
  expect(document.headers.get("etag")).toBe(`"${meta.revision}"`);
  expect(meta.revision).not.toBe(original.revision);
});

it("rolls back file content and quota when a database write fails", async () => {
  const original = await (await write("scene.json", "old")).json();
  await state.pool!.query(`CREATE FUNCTION "${state.schema}".refuse_write() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'simulated write interruption'; END $$;
    CREATE TRIGGER interrupt_write BEFORE UPDATE ON ${table("application_files")} FOR EACH ROW EXECUTE FUNCTION "${state.schema}".refuse_write()`);
  try {
    expect((await write("scene.json", "longer replacement", original.revision)).status).toBe(503);
    expect(await (await request("/files/scene.json")).text()).toBe("old");
    expect(Number((await state.pool!.query(`SELECT used_bytes FROM ${table("application_file_spaces")}`)).rows[0].used_bytes)).toBe(3);
  } finally {
    await state.pool!.query(`DROP TRIGGER interrupt_write ON ${table("application_files")}; DROP FUNCTION "${state.schema}".refuse_write()`);
  }
});

it("isolates users, domains and applications for reads, lists, writes and source handover", async () => {
  await write("private.glb");
  for (const [user, domain, app] of [["bob", "domain-a", "app-a"], ["alice", "domain-b", "app-a"], ["alice", "domain-a", "app-b"]]) {
    expect((await request("/files/private.glb", {}, user, domain, app)).status).toBe(404);
    expect((await (await request("", {}, user, domain, app)).json()).entries).toEqual([]);
    expect((await request("/files/private.glb", { method: "PUT", headers: { "Content-Type": "application/octet-stream", "If-Match": randomUUID() }, body: "overwrite" }, user, domain, app)).status).toBe(412);
  }
  expect((await request("", {}, "alice", "domain-a", "blocked")).status).toBe(403);
  expect((await fetch(`${base}${APPLICATION_FILES_PATH}/app-a?use=main`)).status).toBe(401);
  expect((await request("/source", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "attachment", sessionId: randomUUID(), path: "inputs/a.glb" }) }, "bob")).ok).toBe(false);
  expect(await (await request("/files/private.glb")).text()).toBe("model");
});

it("loads multi-level relative resources from a scoped URL, including parent paths inside the root, and revokes access", async () => {
  await write("scenes/one/scene.json", '{"model":"models/model.gltf"}');
  await write("scenes/one/models/model.gltf", '{"image":"../textures/texture.png"}');
  await write("scenes/one/textures/texture.png", "texture");
  await write("scenes/two/secret.glb", "secret");
  const access = await (await post("/resource-access", { root: "scenes/one/" })).json();
  const entry = new URL("scene.json", base + access.baseUrl);
  const scene = await (await fetch(entry)).json();
  const modelUrl = new URL(scene.model, entry);
  const model = await (await fetch(modelUrl)).json();
  expect(await (await fetch(new URL(model.image, modelUrl))).text()).toBe("texture");
  expect((await fetch(new URL("../two/secret.glb", entry))).ok).toBe(false);
  expect((await fetch(new URL("scene.json", base + access.baseUrl.replace(/\/[A-Za-z0-9_-]{43}\//, `/${"a".repeat(43)}/`)))).status).toBe(403);
  expect((await request(`/resource-access/${access.id}`, { method: "DELETE" })).status).toBe(204);
  expect((await fetch(entry)).status).toBe(403);
  const expired = await (await post("/resource-access", { root: "scenes/one/" })).json();
  await state.pool!.query(`UPDATE ${table("application_file_access")} SET expires_at=now()-interval '1 second' WHERE id=$1`, [expired.id]);
  expect((await fetch(base + expired.baseUrl + "scene.json")).status).toBe(403);
});

it("pages direct children without downloading model content and binds cursors to their directory and owner", async () => {
  for (const path of ["scenes/a/scene.json", "scenes/a/models/m.glb", "scenes/b/scene.json", "scenes/c/scene.json"])
    await write(path);
  const first = await (await request("?prefix=scenes/&limit=2")).json();
  expect((await request("?prefix=scenes/")).headers.get("cache-control")).toBe("private, no-store");
  expect(first.entries.map((item: { path: string }) => item.path)).toEqual(["scenes/a/", "scenes/b/"]);
  const cursor = encodeURIComponent(first.nextCursor);
  expect((await (await request(`?prefix=scenes/&limit=2&cursor=${cursor}`)).json()).entries.map((item: { path: string }) => item.path)).toEqual(["scenes/c/"]);
  expect((await request(`?prefix=scenes/a/&cursor=${cursor}`)).status).toBe(400);
  expect((await request(`?prefix=scenes/&cursor=${cursor}`, {}, "bob")).status).toBe(400);
});

it("copies and moves directories atomically, rejects collisions and refuses implicit recursive deletion", async () => {
  await write("scenes/a/scene.json", '{"model":"models/m.glb"}'); await write("scenes/a/models/m.glb");
  expect((await post("/copy", { source: "scenes/a/", destination: "scenes/b/" })).status).toBe(204);
  expect((await post("/copy", { source: "scenes/a/", destination: "scenes/b/" })).status).toBe(409);
  expect((await post("/move", { source: "scenes/b/", destination: "scenes/c/" })).status).toBe(204);
  expect((await request("/files/scenes/b/scene.json")).status).toBe(404);
  expect((await request("/files/scenes/c/models/m.glb")).status).toBe(200);
  expect((await post("/copy", { source: "scenes/a/", destination: "scenes/a/child/" })).status).toBe(409);
  expect((await post("/remove", { path: "scenes/c/" })).status).toBe(409);
  expect((await post("/remove", { path: "scenes/c/", recursive: true })).status).toBe(204);
  expect((await request("/files/scenes/a/scene.json")).status).toBe(200);
});

it("retains independently saved attachments and skill output after source deletion", async () => {
  for (const kind of ["attachment", "artifact"]) {
    const ref = { kind, sessionId: randomUUID(), ...(kind === "attachment" ? { path: "inputs/model.glb" } : { artifactId: randomUUID() }) };
    const source = await post("/source", ref);
    expect(source.status).toBe(200);
    expect((await write(`scenes/${kind}/model.glb`, Buffer.from(await source.arrayBuffer()))).status).toBe(200);
  }
  state.sourceAlive = false;
  expect(await (await request("/files/scenes/attachment/model.glb")).text()).toBe("attachment-model");
  expect(await (await request("/files/scenes/artifact/model.glb")).text()).toBe("skill-model");
});

it("enforces output, JSON and concurrent quota limits without losing the successful files", async () => {
  vi.stubEnv("APPLICATION_FILES_APP_QUOTA_BYTES", String(50 * 1024 ** 2));
  const results = await Promise.all([write("a.glb", Buffer.alloc(30 * 1024 ** 2)), write("b.glb", Buffer.alloc(30 * 1024 ** 2))]);
  expect(results.map(result => result.status).sort()).toEqual([200, 413]);
  expect((await results.find(result => result.status === 413)!.json()).error.code).toBe("FILE_QUOTA_EXCEEDED");
  expect((await write("scene.json", Buffer.alloc(2 * 1024 ** 2 + 1))).status).toBe(413);
  expect((await write("oversized.glb", Buffer.alloc(50 * 1024 ** 2 + 1))).status).toBe(413);
});

it("rejects absent conditions, ambiguous conditions and noncanonical paths before changing data", async () => {
  const original = await (await write("scene.json", "old")).json();
  expect((await request("/files/scene.json", { method: "PUT", headers: { "Content-Type": "application/octet-stream" }, body: "new" })).status).toBe(428);
  expect((await request("/files/scene.json", { method: "PUT", headers: { "Content-Type": "application/octet-stream", "If-Match": original.revision, "If-None-Match": "*" }, body: "new" })).status).toBe(428);
  expect((await write("bad%25name.glb")).status).toBe(400);
  expect((await write("scene.json/child.glb")).status).toBe(409);
  expect((await post("/remove", { path: "scene.json", ifMatch: randomUUID() })).status).toBe(412);
  expect(await (await request("/files/scene.json")).text()).toBe("old");
});

it("retains committed content after a database reconnection", async () => {
  await write("scene.json", "persistent");
  await state.pool!.end();
  state.pool = new pg.Pool({ connectionString: database });
  expect(await (await request("/files/scene.json")).text()).toBe("persistent");
});
