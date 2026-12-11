import { beforeEach, describe, expect, it, vi } from "vitest";
import { panelReadOperationResultSchema } from "@ontomato/contracts/panel-operations";
import { EXECUTE_DSL_QUERY } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { panelServerOperation } from "../../product-panels/server-operations";
import type {
  PanelOperationHost,
  PanelReadServerOperation,
} from "../../product-panels/server-operations";

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  executeDslViaBackend: vi.fn(),
}));

vi.mock("../../../identity/management", async importOriginal => ({
  ...await importOriginal<typeof import("../../../identity/management")>(),
  assertManagement: mocks.assertManagement,
}));

vi.mock("../../data-query/dsl-executor", async importOriginal => ({
  ...await importOriginal<typeof import("../../data-query/dsl-executor")>(),
  executeDslViaBackend: mocks.executeDslViaBackend,
}));

const executeOp = panelServerOperation(EXECUTE_DSL_QUERY) as PanelReadServerOperation;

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

describe("DSL MQL result section", () => {
  beforeEach(() => {
    mocks.assertManagement.mockReset().mockResolvedValue(undefined);
    mocks.executeDslViaBackend.mockReset();
  });

  it("keeps native draft reads compatible with omitted, draft, and existing object targets", () => {
    expect(executeOp.targetSchema.parse(undefined)).toBeUndefined();
    expect(executeOp.targetSchema.parse({ kind: "draft" })).toEqual({ kind: "draft" });
    const object = { kind: "object", objectType: "platform:DslQuery", primaryKey: "draft-identity" };
    expect(executeOp.targetSchema.parse(object)).toEqual(object);
  });

  it("produces the MQL code section between the data table and raw response when mqls are present", async () => {
    const { describeServerOperation } = await import("../../product-panels/server-operations");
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

  it("keeps the MQL tab visible with empty copy when mqls are missing or empty", async () => {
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

  it("keeps all three sections, empties table and MQL, and defaults to raw on business errors", async () => {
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
});
