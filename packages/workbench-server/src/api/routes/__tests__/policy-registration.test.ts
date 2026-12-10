import express from "express";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { errorHandler } from "../../middleware";

const mocks = vi.hoisted(() => ({
  registeredAgentIds: vi.fn(),
  registeredDomainSkillIds: vi.fn(),
}));

vi.mock("../../../identity/management", () => ({
  requireManagement: () => (_req: unknown, _res: unknown, next: () => void) => next(),
}));

vi.mock("../../../services/assistant/store", () => ({
  assistantStore: {
    registeredAgentIds: mocks.registeredAgentIds,
  },
}));

vi.mock("../../../core/skills/registry/manager", () => ({
  skillRegistryManager: {
    registeredDomainSkillIds: mocks.registeredDomainSkillIds,
  },
}));

describe("policy-registration /registered-targets/check", () => {
  let server: Server;
  let baseUrl: string;

  beforeAll(async () => {
    const { policyRegistrationRouter } = await import("../policy-registration");
    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, { domainId: "dom-1", userId: "user-1", token: "tok" });
      next();
    });
    app.use("/api/platform/governance", policyRegistrationRouter);
    app.use(errorHandler);
    server = app.listen(0, "127.0.0.1");
    await new Promise<void>(resolve => server.once("listening", resolve));
    baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  });

  afterAll(async () => {
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(() => resolve()));
  });

  beforeEach(() => {
    mocks.registeredAgentIds.mockReset();
    mocks.registeredDomainSkillIds.mockReset();
  });

  async function postCheck(targets: Array<{ kind: string; key: string }>) {
    const res = await fetch(`${baseUrl}/api/platform/governance/registered-targets/check`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ targets }),
    });
    return { status: res.status, body: await res.json() };
  }

  it("checks only Phase 2 AGENT and SKILL targets", async () => {
    mocks.registeredAgentIds.mockResolvedValue(["agent-1"]);
    mocks.registeredDomainSkillIds.mockResolvedValue(["skill-1"]);

    const res = await postCheck([
      { kind: "AGENT", key: "agent-1" },
      { kind: "AGENT", key: "agent-missing" },
      { kind: "SKILL", key: "skill-1" },
    ]);

    expect(res.status).toBe(200);
    expect(res.body).toEqual({
      matches: [
        { kind: "AGENT", key: "agent-1" },
        { kind: "SKILL", key: "skill-1" },
      ],
    });
    expect(mocks.registeredAgentIds).toHaveBeenCalledWith("dom-1", ["agent-1", "agent-missing"]);
    expect(mocks.registeredDomainSkillIds).toHaveBeenCalledWith("dom-1", ["skill-1"]);
  });

  it.each(["PANEL", "PROJECTION", "COMPONENT"])("rejects migrated Phase 1 kind %s", async kind => {
    const res = await postCheck([{ kind, key: "obj-1" }]);

    expect(res.status).toBe(400);
    expect(mocks.registeredAgentIds).not.toHaveBeenCalled();
    expect(mocks.registeredDomainSkillIds).not.toHaveBeenCalled();
  });
});
