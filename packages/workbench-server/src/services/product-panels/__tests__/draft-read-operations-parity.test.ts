import { describe, expect, it } from "vitest";
import { draftReadOperationIds } from "@ontomato/contracts/platform-object-types";
import { platformTypeEntries } from "../type-table";

describe("draftReadOperationIds contract parity", () => {
  it("matches every server-registered read operation targeting a draft", () => {
    const serverDraftReads = [...platformTypeEntries().values()].flatMap(({ operations = [] }) =>
      operations
        .filter(({ effect, target }) => effect === "read" && target.source === "draft")
        .map(({ id }) => id),
    );
    expect([...draftReadOperationIds].sort()).toEqual([...serverDraftReads].sort());
  });
});
