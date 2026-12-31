import express, { type Request, type Response, type NextFunction } from "express";
import { timingSafeEqual } from "node:crypto";
import { z } from "zod";
import type pg from "pg";
import { manageResources, parseProfiles, projectResources, type Profiles } from "./resources.js";
import { execute } from "./engine.js";
import { readDelivery, readDrafts } from "./drafts.js";
import { conversation } from "./conversation.js";
import { projectContext } from "./context.js";
import { details } from "./details.js";
import { myWork } from "./mywork.js";
import { catalogue, projects, read } from "./read.js";
import { Refusal, requireThat } from "./contracts.js";

export function http(
  pool: pg.Pool,
  domain: string,
  bridgeKey: string,
  profiles: Profiles = parseProfiles("", { domain, bridgeKey }),
) {
  requireThat(bridgeKey.length >= 32, "INVALID_BRIDGE_CONFIG", 500);
  const app = express();
  app.disable("x-powered-by");
  app.get("/health", (_req, res) => {
    pool
      .query("SELECT id FROM project LIMIT 0")
      .then(() => res.json({ status: "ready" }))
      .catch(() => res.status(503).json({ status: "unavailable" }));
  });
  app.use("/v1", (req, res, next) => {
    const provided = Buffer.from(req.get("authorization") ?? "");
    const expected = Buffer.from("Bearer " + bridgeKey);
    requireThat(
      provided.length === expected.length && timingSafeEqual(provided, expected),
      "BRIDGE_AUTH_REQUIRED",
      401,
    );
    requireThat(req.get("x-taxis-domain") === domain, "DOMAIN_MISMATCH", 403);
    requireThat(!req.get("x-ontomato-execution-context"), "BUILD_TEST_UNSUPPORTED", 422);
    res.set("Cache-Control", "no-store");
    next();
  });
  app.use(express.json({ limit: "1mb" }));
  const actor = (req: Request) => ({
    domain,
    actor: z.string().trim().min(1).max(128).parse(req.get("x-taxis-actor")),
  });
  app.get("/v1/catalogue", (_req, res, next) => {
    catalogue(pool)
      .then((v) => res.json({ ...v, domain }))
      .catch(next);
  });
  app.get("/v1/projects", (req, res, next) => {
    projects(pool, actor(req).actor)
      .then((rows) => res.json({ rows }))
      .catch(next);
  });
  app.post("/v1/conversations", (req, res, next) => {
    conversation(pool, actor(req), req.body)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.post("/v1/project-context", (req, res, next) => {
    projectContext(pool, actor(req), req.body)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.post("/v1/details", (req, res, next) => {
    details(pool, actor(req), req.body)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.post("/v1/my-work", (req, res, next) => {
    myWork(pool, actor(req), req.body, bridgeKey)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.post("/v1/executors", (req, res, next) => {
    if (req.body?.purpose === "delivery") {
      readDelivery(pool, actor(req), req.body)
        .then((result) => res.json(result))
        .catch(next);
      return;
    }
    const lookup = req.body?.purpose === "draft" ? readDrafts : projectResources;
    lookup(pool, profiles, actor(req), req.body)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.post("/v1/admin/executors", (req, res, next) => {
    requireThat(req.get("x-taxis-admin") === "true", "ADMIN_REQUIRED", 403);
    const domainId = req.get("x-taxis-platform-domain");
    const credential = req.get("x-taxis-execution-key");
    const grant = domainId && credential ? { domain: domainId, token: credential } : undefined;
    manageResources(pool, profiles, actor(req).actor, req.body, grant)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.post("/v1/commands", (req, res, next) => {
    execute(pool, actor(req), req.body, profiles)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.get("/v1/projects/:projectId/:reader", (req, res, next) => {
    const projectId = z.string().uuid().parse(req.params.projectId);
    read(pool, actor(req), projectId, req.params.reader)
      .then((result) => res.json(result))
      .catch(next);
  });
  app.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if (error instanceof Refusal)
      return res.status(error.status).json({ code: error.code, detail: error.detail });
    if (error instanceof z.ZodError)
      return res
        .status(422)
        .json({ code: "INVALID_PAYLOAD", fields: error.issues.map((i) => i.path.join(".")) });
    if (error instanceof SyntaxError) return res.status(400).json({ code: "INVALID_JSON" });
    if (error instanceof Error && "code" in error && error.code === "23505")
      return res.status(409).json({ code: "CONFLICT" });
    if (error instanceof Error && "status" in error && error.status === 413)
      return res.status(413).json({ code: "PAYLOAD_LIMIT" });
    console.error("Command failed", error instanceof Error && "code" in error ? error.code : "unclassified");
    return res.status(500).json({ code: "INTERNAL_ERROR" });
  });
  return app;
}
