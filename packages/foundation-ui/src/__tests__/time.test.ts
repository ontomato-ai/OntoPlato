import { describe, expect, it } from "vitest";
import { formatReaderDateTime } from "../time";

describe("reader date-time formatting", () => {
  it("formats an explicit time in the reader locale and local time zone", () => {
    const raw = "2026-12-07T09:53:42.629Z";
    const options = { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" } as const;

    expect(formatReaderDateTime(raw, "en")).toBe(new Intl.DateTimeFormat("en", options).format(new Date(raw)));
    expect(formatReaderDateTime(raw, "zh-CN")).toBe(new Intl.DateTimeFormat("zh-CN", options).format(new Date(raw)));
    expect(formatReaderDateTime(raw, "en")).not.toBe(raw);
  });

  it("leaves non-time input unchanged", () => {
    expect(formatReaderDateTime("not a time", "en")).toBe("not a time");
  });
});
