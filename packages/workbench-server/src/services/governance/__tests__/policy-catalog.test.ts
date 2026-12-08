import { describe, expect, it, vi } from "vitest";

const queryMock = vi.fn();
const channelAgentsMock = vi.fn();

vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query: queryMock }),
  qualifiedTable: (name: string) => `public.${name}`,
}));

vi.mock("../../assistant/store", () => ({
  assistantStore: {
    channelAgents: (...args: unknown[]) => channelAgentsMock(...args),
  },
}));

import { loadPolicyWorkbenchCatalog, readPolicyWorkbenchObjects } from "../policy-catalog";

describe("loadPolicyWorkbenchCatalog", () => {
  it("loads domain panels, projections, components, and all domain agents with localized labels", async () => {
    queryMock
      .mockResolvedValueOnce({
        rows: [
          {
            id: "panel-b",
            definition: { content: { messages: { "zh-CN": { "panel.name": "审批面板" }, en: { "panel.name": "Approval" } } } },
          },
          {
            id: "panel-a",
            definition: { name: "Alpha Panel", description: "First" },
          },
        ],
      })
      .mockResolvedValueOnce({
        rows: [
          {
            id: "proj-1",
            definition: { names: { "zh-CN": "订单投影", en: "Order Projection" }, description: "Orders" },
          },
        ],
      })
      .mockResolvedValueOnce({
        rows: [
          {
            id: "domain-component:d1:badge",
            definition: { name: "Status Badge", description: "Custom badge" },
          },
        ],
      });

    channelAgentsMock.mockResolvedValueOnce([
      { id: "agent-regular", kind: "regular", name: "Assistant", description: "Ask questions about your data" },
      { id: "agent-analysis", kind: "analysis", name: "Analyst", description: "Investigate questions and produce reports" },
      { id: "agent-gov", kind: "knowledge-governance", name: "Knowledge governance", description: "Review business knowledge with traceable evidence" },
      { id: "agent-builder", kind: "app-builder", name: "App builder", description: "Build and publish hosted applications" },
      { id: "agent-ops", kind: "ops-diagnosis", name: "Operations diagnosis", description: "Read evidence and diagnose faults" },
      { id: "agent-renamed-preset", kind: "regular", name: "学院助手", description: "定制描述" },
      { id: "agent-custom", kind: "custom", name: "Teaching Assistant", description: "" },
    ]);

    const catalog = await loadPolicyWorkbenchCatalog("d1", "zh-CN");
    expect(catalog.panels).toEqual([
      { id: "panel-a", label: "Alpha Panel", description: "First" },
      { id: "panel-b", label: "审批面板" },
    ]);
    expect(catalog.projections).toEqual([
      { id: "proj-1", label: "订单投影", description: "Orders" },
    ]);
    expect(catalog.components).toEqual([
      { id: "domain-component:d1:badge", label: "Status Badge", description: "Custom badge" },
    ]);
    expect(catalog.agents).toEqual([
      { id: "agent-regular", label: "智能助手", description: "查询业务数据，解答你的问题" },
      { id: "agent-analysis", label: "分析助手", description: "深入分析业务问题，生成分析报告" },
      { id: "agent-gov", label: "知识治理", description: "审阅业务知识，保留可追溯依据" },
      { id: "agent-builder", label: "应用构建", description: "应用设计、代码生成与发布对话" },
      { id: "agent-ops", label: "运维诊断", description: "依据日志与运行记录诊断问数和分析中的问题，并给出处理建议。" },
      { id: "agent-renamed-preset", label: "学院助手", description: "定制描述" },
      { id: "agent-custom", label: "Teaching Assistant" },
    ]);
    expect(channelAgentsMock).toHaveBeenCalledWith("d1", { query: queryMock });
  });

  it("switches preset agent names to English when requested locale is en and localizes distribution presets", async () => {
    queryMock
      .mockResolvedValueOnce({ rows: [] })
      .mockResolvedValueOnce({ rows: [] })
      .mockResolvedValueOnce({ rows: [] });
    channelAgentsMock.mockResolvedValueOnce([
      { id: "agent-regular", kind: "regular", name: "Assistant", description: "Ask questions about your data" },
    ]);

    const { catalog: enCatalog } = await readPolicyWorkbenchObjects("d1", "en", true);
    expect(enCatalog.agents).toEqual([
      { id: "agent-regular", label: "Assistant", description: "Ask questions about your data" },
      { id: "preset:regular", label: "Assistant" },
      { id: "preset:analysis", label: "Analyst" },
      { id: "preset:knowledge-governance", label: "Knowledge governance" },
    ]);

    queryMock
      .mockResolvedValueOnce({ rows: [] })
      .mockResolvedValueOnce({ rows: [] })
      .mockResolvedValueOnce({ rows: [] });
    channelAgentsMock.mockResolvedValueOnce([]);
    const { catalog: zhCatalog } = await readPolicyWorkbenchObjects("d1", "zh-CN", true);
    expect(zhCatalog.agents).toEqual([
      { id: "preset:regular", label: "智能助手" },
      { id: "preset:analysis", label: "分析助手" },
      { id: "preset:knowledge-governance", label: "知识治理" },
    ]);
  });
});
