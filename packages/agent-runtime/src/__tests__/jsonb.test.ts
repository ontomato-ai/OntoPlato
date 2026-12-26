import { describe, expect, it } from "vitest";
import { jsonbText, sanitizeJsonb } from "../jsonb";

function unstorable(value: unknown): boolean {
  if (typeof value === "string") {
    for (let index = 0; index < value.length; index += 1) {
      const code = value.charCodeAt(index);
      if (code === 0) return true;
      if (code >= 0xd800 && code <= 0xdbff) {
        const low = value.charCodeAt(index + 1);
        if (!(low >= 0xdc00 && low <= 0xdfff)) return true;
        index += 1;
      } else if (code >= 0xdc00 && code <= 0xdfff) return true;
    }
    return false;
  }
  if (value === null || typeof value !== "object") return false;
  if (Array.isArray(value)) return value.some(unstorable);
  if (value instanceof Date || Buffer.isBuffer(value)) return false;
  return Object.entries(value).some(([key, item]) => unstorable(key) || unstorable(item));
}

describe("JSONB text safe copy", () => {
  it("keeps Chinese, non-BMP text, paths, normal JSON and literal backslash-u0000 unchanged", () => {
    const valid = '客户订单 😀🚀 {"name":"测试","rows":[{"size":1}]} C:\\数据\\客户\\表.json \\u0000';
    expect(jsonbText(valid)).toBe(valid);
    expect(sanitizeJsonb({ valid, path: "C:\\data\\客户\\表.json", json: '{"ok":true}' })).toEqual({
      valid, path: "C:\\data\\客户\\表.json", json: '{"ok":true}',
    });
  });

  it("turns only actual NUL and unpaired surrogates into literal escapes", () => {
    expect(jsonbText("前\u0000后")).toBe("前\\u0000后");
    expect(jsonbText("高\uD800低\uDC00间😀")).toBe("高\\ud800低\\udc00间😀");
    expect(jsonbText("前\\u0000后")).toBe("前\\u0000后");
    expect(unstorable(jsonbText("前\u0000后高\uD800低\uDC00间😀"))).toBe(false);
  });

  it("sanitizes a deep storage copy without changing execution input and is idempotent", () => {
    const original = {
      content: [{ type: "text", text: "前\u0000后 😀 \\u0000" }],
      path: "C:\\data\\表.json",
      json: '{"客户":["正常",1,true]}',
      details: { artifactIds: ["a1"] },
    };
    const safe = sanitizeJsonb(original);
    expect(original.content[0]!.text).toContain("\u0000");
    expect(safe.content[0]!.text).toBe("前\\u0000后 😀 \\u0000");
    expect(safe.path).toBe(original.path);
    expect(safe.json).toBe(original.json);
    expect(unstorable(safe)).toBe(false);
    expect(safe).not.toBe(original);
    expect(safe.content).not.toBe(original.content);
    expect(sanitizeJsonb(safe)).toEqual(safe);
  });

  it("keeps ordinary large strings on the fast path", () => {
    const large = "客户订单 😀 C:\\data\\表.json {\"ok\":true} ".repeat(100_000);
    expect(large.length).toBeGreaterThan(1_000_000);
    expect(jsonbText(large)).toBe(large);
    expect(sanitizeJsonb({ large }).large).toBe(large);
  });

  it("reserves safe literal keys before escaping NUL keys in both property orders", () => {
    const literal = "a\\u0000";
    const nul = "a\u0000";
    const expected = { [literal]: "literal", [literal + "#2"]: "nul" };
    expect(sanitizeJsonb({ [nul]: "nul", [literal]: "literal" })).toEqual(expected);
    expect(sanitizeJsonb({ [literal]: "literal", [nul]: "nul" })).toEqual(expected);
  });

  it("skips safe suffix keys and another unsafe key's primary base in both property orders", () => {
    const literal = "a\\u0000";
    const first = sanitizeJsonb({
      [literal]: "literal", [literal + "#2"]: "safe-two", [literal + "#3"]: "safe-three", ["a\u0000"]: "nul",
    });
    const second = sanitizeJsonb({
      ["a\u0000"]: "nul", [literal + "#3"]: "safe-three", [literal + "#2"]: "safe-two", [literal]: "literal",
    });
    const expected = {
      [literal]: "literal", [literal + "#2"]: "safe-two", [literal + "#3"]: "safe-three", [literal + "#4"]: "nul",
    };
    expect(first).toEqual(expected);
    expect(second).toEqual(expected);

    const primaryBase = sanitizeJsonb({ [literal]: "literal", ["a\u0000"]: "nul", ["a\u0000#2"]: "nul-two" });
    expect(primaryBase).toEqual({ [literal]: "literal", [literal + "#2"]: "nul-two", [literal + "#3"]: "nul" });
    expect(sanitizeJsonb({ ["a\u0000#2"]: "nul-two", ["a\u0000"]: "nul", [literal]: "literal" })).toEqual(primaryBase);
  });

  it("keeps arbitrary own JSON keys including __proto__ without changing prototypes", () => {
    const value = { ["__proto__"]: { polluted: true }, constructor: "ctor", prototype: "proto", ["a\u0000"]: "nul" };
    const safe = sanitizeJsonb(value) as Record<string, unknown>;
    expect(Object.getPrototypeOf(value)).toBe(Object.prototype);
    expect(Object.getPrototypeOf(safe)).toBe(Object.prototype);
    expect(Object.prototype.hasOwnProperty.call(safe, "__proto__")).toBe(true);
    expect(safe["__proto__"]).toEqual({ polluted: true });
    expect(safe.constructor).toBe("ctor");
    expect(safe.prototype).toBe("proto");
    expect(({} as Record<string, unknown>).polluted).toBeUndefined();

    const nullPrototype = Object.assign(Object.create(null) as Record<string, unknown>, {
      ["__proto__"]: "x", ["a\u0000"]: "nul",
    });
    const safeNull = sanitizeJsonb(nullPrototype) as Record<string, unknown>;
    expect(Object.getPrototypeOf(safeNull)).toBe(null);
    expect(Object.prototype.hasOwnProperty.call(safeNull, "__proto__")).toBe(true);
    expect(safeNull["__proto__"]).toBe("x");
    expect(safeNull["a\\u0000"]).toBe("nul");
  });

  it("preserves shared references and sanitizes keys that PostgreSQL jsonb cannot store", () => {
    const shared = { text: "a\u0000b" };
    const value = { first: shared, second: shared, ["bad\u0000key"]: "ok" } as Record<string, unknown>;
    const safe = sanitizeJsonb(value) as { first: { text: string }; second: { text: string } };
    expect(safe.first.text).toBe("a\\u0000b");
    expect(safe.first).toBe(safe.second);
    expect(unstorable(safe)).toBe(false);
  });
});
