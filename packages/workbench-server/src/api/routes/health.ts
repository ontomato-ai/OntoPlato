import { Router, type RequestHandler } from "express";
import type { HealthResponse } from "@ontomato/contracts/health";
import { readBuildInfo } from "../../content/build-info";

export function createHealthRouter(): Router {
  const router = Router();
  router.get("/", (_req, res) => {
    res.json({
      status: "ok",
      timestamp: new Date().toISOString(),
    } satisfies HealthResponse);
  });
  return router;
}

export function createBuildInfoRouter(requireMaintenance: RequestHandler): Router {
  const build = readBuildInfo();
  const router = Router();
  router.get("/", requireMaintenance, (_req, res) => {
    res.set("Cache-Control", "no-store").json({ build });
  });
  return router;
}
