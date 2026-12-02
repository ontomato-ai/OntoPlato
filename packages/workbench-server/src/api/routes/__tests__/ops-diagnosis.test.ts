import http from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import opsDiagnosisRouter from "../ops-diagnosis";
import * as evidence from "../../../services/ops-diagnosis/evidence";
import { installWorkbenchIdentity } from "../../../identity/installed";
import type { WorkbenchIdentity } from "../../../identity/types";
import { HttpError } from "../../../utils/errors";
import type { AuthenticatedRequest } from "../../../utils/request-identity";

const { requireManagement } = vi.hoisted(() => ({
  requireManagement: vi.fn((): express.RequestHandler => (_req, _res, next) => next()),
}));
vi.mock("../../../identity/management", () => ({ requireManagement }));

const identity = {
  requireDomainId(value: { domainId?: string | null }) {
    if (!value.domainId) throw new HttpError(401, "Domain required", "UNAUTHENTICATED");
    return value.domainId;
  },
} as unknown as WorkbenchIdentity;

beforeAll(() => {
  installWorkbenchIdentity(identity);
});

// Matches the JSON structure produced by MaintenanceUtil.collectAll() for GET /maintenance/getserviceinfo.
const backendRunningHealth = {
  timestamp: "2026-12-02T14:30:00+08:00",
  hostname: "data-engine-0",
  server: {
    cpu: { system: 1.2, user: 4.5, idle: 94.3, wait: 0, userate: 5.7 },
    memory: { total_gb: 16, used_gb: 6.25, free_gb: 9.75, usage_percent: 39.1 },
    disk: [
      { partition: "/dev/sda1", size: 100, used: 42.5, available: 57.5, usage_percent: 42.5 },
    ],
  },
  backend: {
    service: {
      name: "dataagent-backend",
      status: "running",
      pid: "1",
      user: "matrix",
      cpu_percent: 1.4,
      memory_mb: 512.75,
      uptime_seconds: 3661,
    },
  },
};

async function withServer<T>(run: (baseUrl: string) => Promise<T>): Promise<T> {
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req as AuthenticatedRequest, { domainId: "domain-a", userId: "user-a" });
    next();
  });
  app.use("/api/observe", opsDiagnosisRouter);
  const server = http.createServer(app);
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  try {
    return await run(`http://127.0.0.1:${(server.address() as AddressInfo).port}`);
  } finally {
    await new Promise<void>((done) => server.close(() => done()));
  }
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GET /api/observe/evidence/health", () => {
  it("accepts a real backend getserviceinfo payload with string pid and projects safe fields", async () => {
    const read = vi.spyOn(evidence, "ontologyRead").mockResolvedValue(backendRunningHealth);

    await withServer(async (baseUrl) => {
      const response = await fetch(`${baseUrl}/api/observe/evidence/health`);
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual({
        timestamp: "2026-12-02T14:30:00+08:00",
        hostname: "data-engine-0",
        server: {
          cpu: { userate: 5.7 },
          memory: { total_gb: 16, used_gb: 6.25, usage_percent: 39.1 },
          disk: [{ partition: "/dev/sda1", usage_percent: 42.5 }],
        },
        backend: {
          service: {
            name: "dataagent-backend",
            status: "running",
            pid: "1",
            cpu_percent: 1.4,
            memory_mb: 512.75,
            uptime_seconds: 3661,
          },
        },
      });
      expect(read).toHaveBeenCalledWith("/maintenance/getserviceinfo", expect.any(Object));
    });
  });

  it("accepts the default stopped backend payload with an empty string pid and data envelope", async () => {
    vi.spyOn(evidence, "ontologyRead").mockResolvedValue({
      data: {
        timestamp: "2026-12-02T14:31:00+08:00",
        hostname: "unknown",
        server: {
          cpu: { system: 0, user: 0, idle: 100, wait: 0, userate: 0 },
          memory: { total_gb: 0, used_gb: 0, free_gb: 0, usage_percent: 0 },
          disk: [],
        },
        backend: {
          service: {
            name: "dataagent-backend",
            status: "stopped",
            pid: "",
            user: "matrix",
            cpu_percent: 0,
            memory_mb: 0,
            uptime_seconds: 0,
          },
        },
      },
    });

    await withServer(async (baseUrl) => {
      const response = await fetch(`${baseUrl}/api/observe/evidence/health`);
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual({
        timestamp: "2026-12-02T14:31:00+08:00",
        hostname: "unknown",
        server: {
          cpu: { userate: 0 },
          memory: { total_gb: 0, used_gb: 0, usage_percent: 0 },
          disk: [],
        },
        backend: {
          service: {
            name: "dataagent-backend",
            status: "stopped",
            pid: "",
            cpu_percent: 0,
            memory_mb: 0,
            uptime_seconds: 0,
          },
        },
      });
    });
  });

  it("rejects payloads missing both backend and server sections with 400", async () => {
    vi.spyOn(evidence, "ontologyRead").mockResolvedValue({});

    await withServer(async (baseUrl) => {
      const response = await fetch(`${baseUrl}/api/observe/evidence/health`);
      expect(response.status).toBe(400);
      expect(await response.json()).toMatchObject({ error: { code: "INVALID_REQUEST" } });
    });
  });
});
