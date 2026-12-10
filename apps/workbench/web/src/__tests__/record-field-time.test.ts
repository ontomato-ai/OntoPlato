import { describe, expect, it } from "vitest";
import { displayFieldText } from "../../../../../packages/apps-sdk/src/base/record-field";

describe("record field text display", () => {
  it("does not infer time from an ISO-looking string without a projection declaration", () => {
    const raw = "2026-12-07T09:53:42.629Z";
    expect(displayFieldText(raw, "en", (key) => key)).toBe(raw);
  });

  it("leaves plain text untouched", () => {
    expect(displayFieldText("release-notes", "en", (key) => key)).toBe("release-notes");
  });
});
