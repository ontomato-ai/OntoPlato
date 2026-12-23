import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { expect, it } from "vitest";
import { HttpError } from "../../../utils/errors";
import { codeRefusal, runWithHttpRefusal } from "../local-operations";

it("keeps an attached owner problem with the caller's refusal code", async () => {
  const problem = {
    code: "OWNER_CONFLICT",
    params: { revision: 3 },
    correlationId: "local-operation-fixture",
    detail: "The owner revision advanced",
  };
  const result = await runWithHttpRefusal(async () => {
    throw new HttpError(409, "Stale revision", undefined, undefined, { problem, params: { revision: 2 } });
  }, codeRefusal("SAVE_REFUSED"));
  expect(panelOwnerReceiptSchema.parse(result)).toMatchObject({
    kind: "refusal", code: "SAVE_REFUSED", message: "Stale revision", error: problem,
  });
});

it("preserves owner problem fields on MANAGEMENT_FORBIDDEN refusals", async () => {
  const problem = {
    code: "MANAGEMENT_FORBIDDEN",
    message: "Missing permission",
    correlationId: "mgmt-refusal-fixture",
  };
  const params = { operation: "panels.save", operationLabel: "Save panel" };
  const result = await runWithHttpRefusal(async () => {
    throw new HttpError(403, problem.message, problem.code, undefined, { problem, params });
  });
  expect(panelOwnerReceiptSchema.parse(result)).toEqual({
    kind: "refusal",
    code: "MANAGEMENT_FORBIDDEN",
    message: "Missing permission",
    error: { ...problem, params },
  });
});

it("returns a custom onRefusal verbatim without appending a duplicate error body", async () => {
  const result = await runWithHttpRefusal(async () => {
    throw new HttpError(409, "Raw English upstream message", "PROJECT_DRIFT");
  }, () => ({ kind: "refusal", code: "PROJECT_DRIFT", message: "Localized refusal" }));
  expect(panelOwnerReceiptSchema.parse(result)).toEqual({
    kind: "refusal",
    code: "PROJECT_DRIFT",
    message: "Localized refusal",
  });
});

it("omits a redundant error body for plain local HttpErrors while preserving structured params", async () => {
  const plain = await runWithHttpRefusal(async () => {
    throw new HttpError(409, "Local conflict", "UNCOMMITTED_CHANGED");
  }, codeRefusal("SAVE_REFUSED"));
  expect(panelOwnerReceiptSchema.parse(plain)).toEqual({
    kind: "refusal",
    code: "UNCOMMITTED_CHANGED",
    message: "Local conflict",
  });

  const parameterized = await runWithHttpRefusal(async () => {
    throw new HttpError(403, "You do not have permission to edit this panel", "OBJECT_FORBIDDEN", undefined, {
      source: "java",
      params: { objectKind: "PANEL", objectKindLabel: "Panel", verb: "EDIT", verbLabel: "Edit" },
    });
  }, codeRefusal("SAVE_REFUSED"));
  expect(panelOwnerReceiptSchema.parse(parameterized)).toEqual({
    kind: "refusal",
    code: "OBJECT_FORBIDDEN",
    message: "You do not have permission to edit this panel",
    error: {
      code: "OBJECT_FORBIDDEN",
      message: "You do not have permission to edit this panel",
      params: { objectKind: "PANEL", objectKindLabel: "Panel", verb: "EDIT", verbLabel: "Edit" },
    },
  });
});
