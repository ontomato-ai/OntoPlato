import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as operations from "../../../services/product-panels/operations";
import { panelOperationsRouter } from "../product-panels";

const intentId = "55555555-5555-4555-8555-555555555555";
const resolution = {
  code: "GEWU_WRITE_NOT_APPLIED_VERIFIED" as const,
  method: "trusted-ontology-readback" as const,
  verifiedAt: "2026-01-01T00:00:00.000Z",
  verifiedBy: "owner",
  effectDigest: "e".repeat(64),
  target: { projectId: 7, ontologyId: 9, action: "batch_write" },
  evidence: { status: "published", version: "v1.0", objectCount: 12, attributeCount: 139,
    relationshipCount: 15, expectedKeyCount: 56, matchedKeyCount: 0 as const },
};
const listed = {
  complete: true as const,
  items: [{
    intentId, operationId: "modeling.gewu_writeOntology", label: "更新格物工作台", state: "unknown" as const,
    action: "batch_write", ontologyId: 9, expectedRevision: "-", scopeHash: "-",
    sessionId: "66666666-6666-4666-8666-666666666666", rootSessionId: null, sourceKind: "agent-page" as const,
    counts: { objects: 4, attributes: 45, relationships: 7, domains: 0 }, scopeValid: true,
    effectDigest: "e".repeat(64), canReconcile: true, nextStep: "explicit-owner-reconcile" as const,
  }],
};
const servers: Server[] = [];

async function listen(app: express.Express) {
  const server = app.listen(0, "127.0.0.1");
  servers.push(server);
  await new Promise<void>(resolve => server.once("listening", resolve));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}

afterEach(async () => {
  vi.restoreAllMocks();
  await Promise.all(servers.splice(0).map(server => new Promise<void>((resolve, reject) => {
    server.closeAllConnections();
    server.close(error => error ? reject(error) : resolve());
  })));
});

describe("owner-scoped unsettled write routes", () => {
  it("lists the authenticated owner's records and invokes explicit reconcile only with confirm true", async () => {
    const list = vi.spyOn(operations, "listUnsettledPanelWrites").mockResolvedValue(listed);
    const reconcile = vi.spyOn(operations, "reconcileUnsettledPanelWrite")
      .mockResolvedValue({ intentId, resolution, alreadyRecorded: false });
    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, { userId: "owner", domainId: "domain", locale: "zh-CN" });
      next();
    });
    app.use("/api", panelOperationsRouter);
    const host = await listen(app);

    const response = await fetch(host + "/api/panel-operations/unsettled-writes");
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(listed);
    expect(list).toHaveBeenCalledWith({ domainId: "domain", userId: "owner" }, expect.objectContaining({ locale: "zh-CN" }));

    const missingConfirm = await fetch(host + `/api/panel-operations/intents/${intentId}/reconcile-write`, {
      method: "POST", headers: { "content-type": "application/json" }, body: "{}",
    });
    expect(missingConfirm.status).toBe(400);
    expect(reconcile).not.toHaveBeenCalled();

    const reconciled = await fetch(host + `/api/panel-operations/intents/${intentId}/reconcile-write`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ confirm: true }),
    });
    expect(reconciled.status).toBe(200);
    expect(await reconciled.json()).toEqual({ intentId, resolution, alreadyRecorded: false });
    expect(reconcile).toHaveBeenCalledWith(
      { domainId: "domain", userId: "owner" },
      expect.objectContaining({ locale: "zh-CN" }),
      intentId,
    );
  });
});