import { beforeEach, describe, expect, it, vi } from "vitest";

const channelAgentsMock = vi.fn();
const readStoredPolicyCatalogMock = vi.fn();

vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...(await original<typeof import("../../../infrastructure/product-storage-client")>()),
  readStoredPolicyCatalog: (...args: unknown[]) => readStoredPolicyCatalogMock(...args),
}));

vi.mock("../../assistant/store", () => ({
  assistantStore: {
    channelAgents: (...args: unknown[]) => channelAgentsMock(...args),
  },
}));

import { loadPolicyAgentCatalog, loadPolicyWorkbenchCatalog, readPolicyWorkbenchObjects } from "../policy-catalog";

describe("loadPolicyWorkbenchCatalog", () => {
  beforeEach(() => {
    readStoredPolicyCatalogMock.mockReset();
    channelAgentsMock.mockReset();
  });

  it("loads panels, projections, and components from Java policy-catalog and merges domain agents", async () => {
    readStoredPolicyCatalogMock.mockResolvedValueOnce({
      panels: [
        { id: "panel-a", label: "Alpha Panel", description: "First", ownerId: "owner-1" },
        { id: "panel-b", label: "审批面板" },
      ],
      projections: [
        { id: "proj-1", label: "订单投影", description: "Orders" },
      ],
      components: [
        { id: "domain-component:d1:badge", label: "Status Badge", description: "Custom badge", ownerId: "owner-2" },
      ],
    });

    channelAgentsMock.mockResolvedValueOnce([
      { id: "agent-regular", kind: "regular", name: "Assistant", description: "Ask questions about your data", owner_id: null },
      { id: "agent-analysis", kind: "analysis", name: "Analyst", description: "Investigate questions and produce reports", owner_id: null },
      { id: "agent-gov", kind: "knowledge-governance", name: "Knowledge governance", description: "Review business knowledge with traceable evidence", owner_id: null },
      { id: "agent-builder", kind: "app-builder", name: "App builder", description: "Build and publish hosted applications", owner_id: null },
      { id: "agent-ops", kind: "ops-diagnosis", name: "Quality diagnosis", description: "Read evidence and diagnose faults", owner_id: null },
      { id: "agent-renamed-preset", kind: "regular", name: "学院助手", description: "定制描述", owner_id: null },
      { id: "agent-custom", kind: "custom", name: "Teaching Assistant", description: "", owner_id: "owner-3" },
    ]);

    const catalog = await loadPolicyWorkbenchCatalog("d1", "zh-CN");
    expect(readStoredPolicyCatalogMock).toHaveBeenCalledWith({
      domainId: "d1",
      locale: "zh-CN",
      includeDistribution: false,
    });
    expect(catalog.panels).toEqual([
      { id: "panel-a", label: "Alpha Panel", description: "First", ownerId: "owner-1" },
      { id: "panel-b", label: "审批面板" },
    ]);
    expect(catalog.projections).toEqual([
      { id: "proj-1", label: "订单投影", description: "Orders" },
    ]);
    expect(catalog.components).toEqual([
      { id: "domain-component:d1:badge", label: "Status Badge", description: "Custom badge", ownerId: "owner-2" },
    ]);
    expect(catalog.agents).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: "agent-analysis", label: expect.any(String) }),
      { id: "agent-renamed-preset", label: "学院助手", description: "定制描述" },
      { id: "agent-custom", label: "Teaching Assistant", ownerId: "owner-3" },
    ]));
    expect(catalog.agents.find(agent => agent.id === "agent-analysis")?.label).not.toBe("Analyst");
    expect(channelAgentsMock).toHaveBeenCalledWith("d1");
  });

  it("requests distribution products and preserves ownerIds from Java policy-catalog", async () => {
    readStoredPolicyCatalogMock.mockResolvedValue({
      panels: [{ id: "builtin-product-home", label: "Home", ownerId: null }],
      projections: [],
      components: [
        { id: "@ontomato/sdk:ObjectList", label: "ObjectList" },
        { id: "chora:Card", label: "chora:Card" },
        { id: "domain-component:badge", label: "Badge", ownerId: "owner-c" },
      ],
    });
    channelAgentsMock.mockResolvedValueOnce([
      { id: "agent-regular", kind: "regular", name: "Assistant", description: "Ask questions about your data", owner_id: null },
    ]);

    const { catalog: enCatalog, ownerIds } = await readPolicyWorkbenchObjects("d1", "en", true);
    expect(readStoredPolicyCatalogMock).toHaveBeenCalledWith({
      domainId: "d1",
      locale: "en",
      includeDistribution: true,
    });
    expect(enCatalog.agents).toEqual([
      { id: "agent-regular", label: "Assistant", description: "Ask questions about your data" },
    ]);
    expect(enCatalog.components).toContainEqual({ id: "@ontomato/sdk:ObjectList", label: "ObjectList" });
    expect(enCatalog.components).toContainEqual({ id: "chora:Card", label: "chora:Card" });
    expect(ownerIds.PANEL.get("builtin-product-home")).toBeNull();
    expect(ownerIds.COMPONENT.get("domain-component:badge")).toBe("owner-c");
    expect(ownerIds.COMPONENT.get("chora:Card")).toBeNull();
  });

  it("loads only domain agents without requesting Java policy-catalog", async () => {
    channelAgentsMock.mockResolvedValueOnce([
      { id: "agent-custom", kind: "custom", name: "Course Assistant", description: "Helps students", owner_id: "owner-1" },
    ]);

    const agents = await loadPolicyAgentCatalog("d1", "en");
    expect(readStoredPolicyCatalogMock).not.toHaveBeenCalled();
    expect(channelAgentsMock).toHaveBeenCalledWith("d1");
    expect(agents).toEqual([
      { id: "agent-custom", label: "Course Assistant", description: "Helps students", ownerId: "owner-1" },
    ]);
  });
});
