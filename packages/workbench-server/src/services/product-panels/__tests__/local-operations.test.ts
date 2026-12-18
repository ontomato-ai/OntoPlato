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
    throw new HttpError(409, "Stale revision", undefined, undefined, { problem });
  }, codeRefusal("SAVE_REFUSED"));
  expect(panelOwnerReceiptSchema.parse(result)).toMatchObject({
    kind: "refusal", code: "SAVE_REFUSED", error: problem,
  });
});

it("normalizes an HttpError alongside a custom form refusal", async () => {
  const params = { field: "name" };
  const result = await runWithHttpRefusal(async () => {
    throw new HttpError(422, "Invalid field", "INVALID_NAME", undefined, { params, technicalDetail: "A reserved name was used" });
  }, () => ({ kind: "refusal", code: "INVALID_FORM", message: "Check the form" }));
  expect(panelOwnerReceiptSchema.parse(result)).toMatchObject({
    kind: "refusal",
    code: "INVALID_FORM",
    error: { code: "INVALID_NAME", params, detail: "A reserved name was used" },
  });
});
