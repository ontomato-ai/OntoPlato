import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { panelReadOperationResultSchema } from "@ontomato/contracts/panel-operations";
import { EXECUTE_DSL_QUERY } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { installContentLayout } from "@ontomato/workbench-server";
import { opsDiagnosisReadOperations } from "@ontomato/workbench-server/services/ops-diagnosis/panel-operations";
import type {
  PanelOperationHost,
  PanelReadServerOperation,
} from "@ontomato/workbench-server/services/product-panels/server-operations";
import { registerEnterpriseDslMqlSection } from "../dsl-mql-section";

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  executeDslViaBackend: vi.fn(),
}));

vi.mock("@ontomato/workbench-server/identity/management", async importOriginal => ({
  ...await importOriginal<typeof import("@ontomato/workbench-server/identity/management")>(),
  assertManagement: mocks.assertManagement,
}));

vi.mock("@ontomato/workbench-server/services/data-query/dsl-executor", async importOriginal => ({
  ...await importOriginal<typeof import("@ontomato/workbench-server/services/data-query/dsl-executor")>(),
  executeDslViaBackend: mocks.executeDslViaBackend,
}));

const executeOp = opsDiagnosisReadOperations.find(
  (operation) => operation.handlerRef === EXECUTE_DSL_QUERY,
) as PanelReadServerOperation;

function makeHost(locale: string): PanelOperationHost {
  const actor = {
    owner: { userId: "u-ops", domainId: "d-ops" },
    credentials: { token: "tok", apiKey: undefined },
  };
  return {
    initiator: actor,
    executor: actor,
    locale,
    requestWorkbench: async () => new Response(null, { status: 500 }),
    request: async () => new Response(null, { status: 500 }),
  };
}

const dslDraftCall = {
  target: { kind: "draft" as const },
  input: { draft: { dsl: '{"problem":"List servers","answer":{"steps":[]}}' }, parameters: {} },
};

describe("企业版 DSL MQL 结果段提供者", () => {
  let unregister: (() => void) | null = null;

  beforeEach(() => {
    mocks.assertManagement.mockReset().mockResolvedValue(undefined);
    mocks.executeDslViaBackend.mockReset();
  });

  afterEach(() => {
    unregister?.();
    unregister = null;
  });

  it("注册后在有 mqls 时生成 MQL 代码段且位于数据表与原始响应之间", async () => {
    unregister = registerEnterpriseDslMqlSection();
    installContentLayout({ runtimeRoot: process.cwd(), publicSkillsRoot: process.cwd(), prompts: [], knowledgeRoot: process.cwd(), runtimeResources: [] });
    const { describeServerOperation } = await import("@ontomato/workbench-server/services/product-panels/server-operations");
    for (const [locale, label, emptyText] of [
      ["zh-CN", "MQL 语句", "暂无 MQL"],
      ["en", "MQL Statement", "No MQL"],
    ]) {
      const descriptor = await describeServerOperation(executeOp, locale, "executeDsl");
      expect(descriptor.resultSections?.map(section => section.id)).toEqual(["table", "mql", "raw"]);
      expect(descriptor.resultSections?.[1]).toEqual({ id: "mql", label, kind: "code", language: "javascript", emptyText });
    }
    expect(mocks.executeDslViaBackend).not.toHaveBeenCalled();

    mocks.executeDslViaBackend.mockResolvedValue({
      data: [{
        problem: "List servers",
        answer: [{ id: "s1", status: "ok" }],
        mqls: ["MATCH (n:Server) RETURN n", "MATCH (n:Server) RETURN count(n)"],
      }],
    });

    const host = makeHost("zh-CN");
    const zhResult = panelReadOperationResultSchema.parse(await executeOp.execute(host, dslDraftCall));
    expect(mocks.assertManagement).toHaveBeenCalledWith(
      workbenchManagement.opsDslExecute, host.executor.owner, host.executor.credentials,
    );
    expect(zhResult.kind).toBe("sections");
    if (zhResult.kind === "sections") {
      expect(zhResult.sections.map((section) => section.id)).toEqual(["table", "mql", "raw"]);
      expect(zhResult.sections[1]).toEqual({
        id: "mql",
        label: "MQL 语句",
        kind: "code",
        language: "javascript",
        content: "MATCH (n:Server) RETURN n\n\nMATCH (n:Server) RETURN count(n)",
        emptyText: "暂无 MQL",
      });
    }

    const enResult = panelReadOperationResultSchema.parse(
      await executeOp.execute(makeHost("en"), dslDraftCall),
    );
    expect(enResult.kind).toBe("sections");
    if (enResult.kind === "sections") {
      expect(enResult.sections.map((section) => section.id)).toEqual(["table", "mql", "raw"]);
      expect(enResult.sections[1]).toEqual({
        id: "mql",
        label: "MQL Statement",
        kind: "code",
        language: "javascript",
        content: "MATCH (n:Server) RETURN n\n\nMATCH (n:Server) RETURN count(n)",
        emptyText: "No MQL",
      });
    }
  });

  it("注册后在无 mqls 或空 mqls 时仍保留 MQL 页签并给出空提示文案", async () => {
    unregister = registerEnterpriseDslMqlSection();

    for (const entry of [
      { problem: "No mql field", answer: [] },
      { problem: "Empty mqls", answer: [], mqls: [] },
    ]) {
      mocks.executeDslViaBackend.mockResolvedValueOnce({ data: [entry] });

      const result = panelReadOperationResultSchema.parse(
        await executeOp.execute(makeHost("zh-CN"), dslDraftCall),
      );
      expect(result.kind).toBe("sections");
      if (result.kind === "sections") {
        expect(result.sections.map((section) => section.id)).toEqual(["table", "mql", "raw"]);
        expect(result.sections[1]).toEqual({
          id: "mql",
          label: "MQL 语句",
          kind: "code",
          language: "javascript",
          content: "",
          emptyText: "暂无 MQL",
        });
      }
    }
  });

  it("遇到 HTTP 2xx 业务错误（{ error, dsl }）时保持三段结构、清空数据表与 MQL，并默认切到 raw 页签", async () => {
    unregister = registerEnterpriseDslMqlSection();
    const errorPayload = { error: "Invalid DSL expression", dsl: { problem: "bad", answer: { steps: [] } } };
    mocks.executeDslViaBackend.mockResolvedValueOnce(errorPayload);

    const result = panelReadOperationResultSchema.parse(
      await executeOp.execute(makeHost("zh-CN"), dslDraftCall),
    );
    expect(result).toMatchObject({
      kind: "sections",
      defaultSectionId: "raw",
      sections: [
        { id: "table", kind: "records", columns: [], rows: [] },
        { id: "mql", label: "MQL 语句", kind: "code", language: "javascript", content: "", emptyText: "暂无 MQL" },
        { id: "raw", kind: "json", value: errorPayload },
      ],
    });
  });

  it("注销提供者后恢复为仅返回数据表与原始响应两段", async () => {
    unregister = registerEnterpriseDslMqlSection();
    unregister();
    unregister = null;

    mocks.executeDslViaBackend.mockResolvedValue({ data: [{ answer: [{ id: "s1" }], mqls: ["MATCH (n) RETURN n"] }] });

    const result = panelReadOperationResultSchema.parse(
      await executeOp.execute(makeHost("zh-CN"), dslDraftCall),
    );
    expect(result.kind).toBe("sections");
    if (result.kind === "sections") {
      expect(result.sections.map((section) => section.id)).toEqual(["table", "raw"]);
    }
  });
});
