import { expect, it, vi } from "vitest";
import { APPLICATION_CREATE_DRAFT } from "@ontomato/contracts/platform-object-types";

const mocks = vi.hoisted(() => ({ createDraftProject: vi.fn() }));

vi.mock("../project-service", async original => ({
  ...await original<typeof import("../project-service")>(),
  createDraftProject: mocks.createDraftProject,
}));

const { panelServerOperation } = await import("../../product-panels/server-operations");

it("refuses invalid draft fields with the reader's localized limits instead of raw zod text", async () => {
  const create = panelServerOperation(APPLICATION_CREATE_DRAFT);
  if (create.kind !== "form.save") throw new Error("Expected a form save");
  const host = {
    locale: "zh-CN",
    executor: { owner: { domainId: "tenant-1", userId: "user-1" }, credentials: { token: "tok", locale: "zh-CN" } },
  } as unknown as Parameters<typeof create.execute>[0];
  const outcome = await create.execute(host, { kind: "draft" }, { values: { name: " ", description: "x".repeat(1001) } }, "intent");
  expect(mocks.createDraftProject).not.toHaveBeenCalled();
  const errors = [
    { field: "/name", code: "required", message: "此项必填。" },
    { field: "/description", code: "value_too_long", message: "最多 1000 个字符。" },
  ];
  expect(outcome).toEqual({
    kind: "refusal",
    code: "INVALID_REQUEST",
    message: "此项必填。",
    errors,
    error: { code: "INVALID_REQUEST", message: "此项必填。", fieldErrors: errors },
  });
});
