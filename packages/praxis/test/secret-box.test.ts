import { describe, expect, it } from "vitest";
import { openJson, sealJson } from "../src/secret-box.js";

describe("Praxis domain secrets", () => {
  it("encrypts and authenticates stored domain configuration", () => {
    const secret = "0123456789abcdef";
    const value = {
      domainId: "domain-a",
      password: "platform-password",
      readerPassword: "reader-password",
    };
    const sealed = sealJson(value, secret);

    expect(sealed).not.toContain("platform-password");
    expect(openJson(sealed, secret)).toEqual(value);
    expect(() => openJson(sealed, `${secret}-wrong`)).toThrow();
  });
});
