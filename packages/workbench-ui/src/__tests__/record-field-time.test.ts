import { describe, expect, it } from "vitest";
import { displayFieldText } from "../../../apps-sdk/src/base/record-field";

describe("record field time display", () => {
  it("formats ISO date-times in the reader locale instead of showing the raw timestamp", () => {
    const raw = "2026-12-07T09:53:42.629Z";
    const formatted = displayFieldText(raw, "en", (key) => key);

    expect(formatted).not.toBe(raw);
    expect(formatted).toBe(new Intl.DateTimeFormat("en", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).format(new Date(raw)));
  });

  it("leaves plain text and date-times without an offset untouched", () => {
    expect(displayFieldText("release-notes", "en", (key) => key)).toBe("release-notes");
    expect(displayFieldText("2026-12-07T09:53:42", "en", (key) => key)).toBe("2026-12-07T09:53:42");
  });
});
