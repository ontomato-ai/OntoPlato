import { describe, expect, it } from "vitest";
import { z } from "zod";
import { rebaseForwardedUnionIssue } from "@ontomato/contracts/zod-field-issues";
import { fieldIssue } from "@ontomato/contracts/zod-field-rules";
import { zodIssuesToFieldErrors } from "../zod-field-errors";

describe("zod-field-errors", () => {
  it("localizes required, maxLength, numeric bounds, and format constraints without raw English Zod text", () => {
    const schema = z.object({
      name: z.string().trim().min(1).max(200),
      description: z.string().max(10),
      count: z.number().int().min(1).max(5),
      endpoint: z.string().url(),
      mode: z.enum(["a", "b"]),
    });

    const parsed = schema.safeParse({
      name: "   ",
      description: "12345678901",
      count: 0,
      endpoint: "not-a-url",
      mode: "c",
    });
    expect(parsed.success).toBe(false);
    if (parsed.success) return;

    const zhErrors = zodIssuesToFieldErrors(parsed.error.issues, { locale: "zh-CN" });
    expect(zhErrors).toEqual([
      { field: "/name", code: "required", message: "此项必填。" },
      { field: "/description", code: "value_too_long", message: "最多 10 个字符。" },
      { field: "/count", code: "invalid_number", message: "不能小于 1。" },
      { field: "/endpoint", code: "invalid_format", message: "请输入有效的网址。" },
      { field: "/mode", code: "invalid_option", message: "请选择有效选项。" },
    ]);

    const enErrors = zodIssuesToFieldErrors(parsed.error.issues, { locale: "en" });
    expect(enErrors).toEqual([
      { field: "/name", code: "required", message: "This field is required." },
      { field: "/description", code: "value_too_long", message: "Must be at most 10 characters." },
      { field: "/count", code: "invalid_number", message: "Must be at least 1." },
      { field: "/endpoint", code: "invalid_format", message: "Enter a valid URL." },
      { field: "/mode", code: "invalid_option", message: "Select a valid option." },
    ]);
  });

  it("unwraps union issues and rebases relative paths emitted through transform ctx.addIssue", () => {
    const inner = z.object({
      inputs: z.record(z.string(), z.union([
        z.object({ frameState: z.string().min(1) }).strict(),
        z.object({ literal: z.string() }).strict(),
      ])),
    });
    const outer = z.object({
      entries: z.array(z.unknown().transform((val, ctx) => {
        const res = inner.safeParse(val);
        if (res.success) return res.data;
        for (const issue of res.error.issues) ctx.addIssue(rebaseForwardedUnionIssue(issue, ctx.path));
        return z.NEVER;
      })),
    });

    const parsed = outer.safeParse({ entries: [{ inputs: { term: 1 } }] });
    expect(parsed.success).toBe(false);
    if (parsed.success) return;

    expect(zodIssuesToFieldErrors(parsed.error.issues, { locale: "zh-CN" })).toEqual([
      { field: "/entries/0/inputs/term", code: "invalid_object", message: "请填写对象。" },
    ]);
  });

  it("localizes a contract refinement by its key for the owning panel and by its rule for any other owner", () => {
    const parsed = z.string()
      .refine((value) => value.length > 0, { message: "An API key is required", ...fieldIssue("apiKeyRequired", "required") })
      .safeParse("");
    expect(parsed.success).toBe(false);
    if (parsed.success) return;

    expect(zodIssuesToFieldErrors(parsed.error.issues, { locale: "zh-CN" })).toEqual([
      { field: "/", code: "required", message: "此项必填。" },
    ]);
    expect(zodIssuesToFieldErrors(parsed.error.issues, { locale: "zh-CN", issueMessages: "panels.modelSettings.errors" })).toEqual([
      { field: "/", code: "required", message: "请填写 API 密钥。" },
    ]);
  });
});
