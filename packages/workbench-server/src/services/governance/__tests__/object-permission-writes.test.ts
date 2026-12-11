import { beforeEach, describe, expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";

vi.mock("../../../utils/backend-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../utils/backend-client")>();
  return {
    ...actual,
    backendPost: vi.fn(),
  };
});

vi.mock("../../product-panels/current", () => ({
  loadCurrentProduct: vi.fn(),
}));

vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: vi.fn(),
  qualifiedTable: (name: string) => name,
}));

vi.mock("../../product-governance/service-authentication", () => ({
  productDefinitionOwnerHeaders: () => ({ "X-Ontomato-Query-Service-Token": "test" }),
}));

vi.mock("../../assistant/store", () => ({
  assistantStore: {
    agent: vi.fn(),
  },
}));

import { backendPost } from "../../../utils/backend-client";
import { loadCurrentProduct } from "../../product-panels/current";
import { assistantStore } from "../../assistant/store";
import { governanceCompositeWrites } from "../object-permission-reads";
import type { PanelOperationHost } from "../../product-panels/server-operations";

const host = {
  locale: "en",
  executor: {
    owner: { domainId: "domain-a", userId: "user-1" },
    credentials: { token: "jwt-1", domainId: "domain-a", userId: "user-1" },
  },
} as unknown as PanelOperationHost;

beforeEach(() => {
  vi.clearAllMocks();
});

describe("governanceCompositeWrites permissionPolicies.changeObjectPermission", () => {
  const write = governanceCompositeWrites["permissionPolicies.changeObjectPermission"];

  it("sends a built-in panel USE grant to the Java policy owner", async () => {
    const id = "builtin-product-panel";
    vi.mocked(loadCurrentProduct).mockResolvedValueOnce({
      domainId: null,
      ownerId: null,
      definition: { name: "Builtin Panel" },
    } as never);
    const grant = { kind: "PANEL", id, action: "setPolicyGrant", policyId: "pol-1", level: "USE" };
    vi.mocked(backendPost).mockResolvedValueOnce({
      text: JSON.stringify({ kind: "PANEL", id, action: grant.action, policyId: grant.policyId, changed: true }),
    } as never);

    await expect(write(host, null, grant, "intent-1")).resolves.toMatchObject({ id, changed: true });
    expect(backendPost).toHaveBeenCalledWith(
      "permissionPolicies.changeObjectPermission",
      expect.stringContaining("/authorization/objects/change"),
      { ...grant, ownerFacts: { ownerId: null, state: "PUBLISHED" } },
      expect.any(Object),
    );
  });

  it("refuses missing or cross-domain agents without calling Java authorization", async () => {
    vi.mocked(assistantStore.agent).mockRejectedValueOnce(new HttpError(404, "Agent not found", "NOT_FOUND"));

    await expect(
      write(host, null, {
        kind: "AGENT",
        id: "11111111-1111-4111-8111-111111111111",
        action: "setPolicyGrant",
        policyId: "pol-1",
        level: "VIEW",
      }, "intent-1"),
    ).rejects.toMatchObject({ status: 404, code: "NOT_FOUND" });
    expect(backendPost).not.toHaveBeenCalled();
  });

  it("attaches resolved ownerFacts for valid domain panels", async () => {
    vi.mocked(loadCurrentProduct).mockResolvedValueOnce({
      domainId: "domain-a",
      ownerId: "author-1",
      definition: { name: "Sales Panel" },
    } as never);
    vi.mocked(backendPost).mockResolvedValueOnce({
      text: JSON.stringify({
        kind: "PANEL",
        id: "panel-sales",
        policyId: "pol-1",
        action: "setPolicyGrant",
        changed: true,
      }),
    } as never);

    const result = await write(host, null, {
      kind: "PANEL",
      id: "panel-sales",
      action: "setPolicyGrant",
      policyId: "pol-1",
      level: "EDIT",
    }, "intent-1");

    expect(result).toEqual({
      kind: "PANEL",
      id: "panel-sales",
      policyId: "pol-1",
      action: "setPolicyGrant",
      changed: true,
    });
    expect(backendPost).toHaveBeenCalledWith(
      "permissionPolicies.changeObjectPermission",
      expect.stringContaining("/authorization/objects/change"),
      expect.objectContaining({
        kind: "PANEL",
        id: "panel-sales",
        ownerFacts: { ownerId: "author-1", state: "PUBLISHED" },
      }),
      expect.any(Object),
    );
  });
});
