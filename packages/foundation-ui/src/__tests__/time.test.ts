import { describe, expect, it } from "vitest";
import { formatIsoDateTimeText, formatReaderDateTime, isIsoDateTimeText } from "../time";

describe("reader date-time formatting", () => {
  it("recognizes only ISO date-times carrying a zone offset", () => {
    expect(isIsoDateTimeText("2026-12-07T09:53:42.629Z")).toBe(true);
    expect(isIsoDateTimeText("2026-12-09T12:00:00+08:00")).toBe(true);
    expect(isIsoDateTimeText("2026-12-07")).toBe(false);
    expect(isIsoDateTimeText("2026-12-07T09:53:42")).toBe(false);
    expect(isIsoDateTimeText("not a time")).toBe(false);
  });

  it("formats an ISO instant in the reader locale and local time zone", () => {
    const raw = "2026-12-07T09:53:42.629Z";
    const options = { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" } as const;

    expect(formatIsoDateTimeText(raw, "en")).toBe(new Intl.DateTimeFormat("en", options).format(new Date(raw)));
    expect(formatIsoDateTimeText(raw, "zh-CN")).toBe(new Intl.DateTimeFormat("zh-CN", options).format(new Date(raw)));
    expect(formatIsoDateTimeText(raw, "en")).not.toBe(raw);
  });

  it("formats server offset timestamps and leaves non-time input unchanged", () => {
    expect(formatReaderDateTime("2026-12-09T12:00:00+08:00", "en")).not.toBe("2026-12-09T12:00:00+08:00");
    expect(formatReaderDateTime("not a time", "en")).toBe("not a time");
  });
});
