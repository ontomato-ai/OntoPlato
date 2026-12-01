import { describe, expect, it } from "vitest";
import { loginLocation, standalonePage, platformPages, safeRedirect } from "../paths";

const origin = "https://platform.test";
const root = platformPages("/api", `${origin}/`);
const prefixed = platformPages(`${origin}/wenshu/api/`, `${origin}/wenshu/ontology-manager/`);

describe("deployment root", () => {
  it("both pages derive the same root from their own API base", () => {
    expect(root.root).toBe("/");
    expect(root.legacyManager).toBe("/ontology-manager/");
    expect(prefixed.root).toBe("/wenshu/");
    expect(prefixed.legacyManager).toBe("/wenshu/ontology-manager/");
    expect(platformPages("../api", `${origin}/wenshu/ontology-manager/config.js`)).toMatchObject(prefixed);
  });
});

describe("login redirect validation", () => {
  it.each([
    ["/wenshu/#/chat", "/wenshu/#/chat"],
    ["/wenshu/ontology-manager/#/assets/metrics", "/wenshu/#/ontology/assets/metrics"],
    ["/wenshu/ontology-manager/", "/wenshu/?__manager=1"],
    ["/wenshu/?lang=x#/admin/audit-log?page=2", "/wenshu/?lang=x#/admin/audit-log?page=2"],
    ["/wenshu/ontology-manager/#/super-admin", "/wenshu/#/super-admin"],
  ])("accepts the page entry %s", (value, expected) => {
    expect(safeRedirect(value, prefixed, origin)).toBe(expected);
  });

  it.each([
    ["an external URL", "https://evil.test/wenshu/"],
    ["a scheme", "javascript:alert(1)"],
    ["a protocol-relative URL", "//evil.test/wenshu/"],
    ["a backslash", "/\\evil.test/wenshu/"],
    ["a backslash inside", "/wenshu\\..\\x/"],
    ["a control character", "/wenshu/\n#/chat"],
    ["a tab", "/wenshu/\t"],
    ["a relative path", "wenshu/#/chat"],
    ["another deployment prefix", "/other/#/chat"],
    ["the prefix without the trailing slash", "/wenshu#/chat"],
    ["the API", "/wenshu/api/data-query/sso/logout"],
    ["a static resource", "/wenshu/logo.png"],
    ["the Manager config", "/wenshu/ontology-manager/config.js"],
    ["a dot segment", "/wenshu/x/../"],
    ["an encoded dot segment", "/wenshu/%2e%2e/wenshu/"],
    ["an encoded slash", "/wenshu%2Fontology-manager/"],
    ["the login page", "/wenshu/ontology-manager/#/login?redirect=%2Fwenshu%2F"],
    ["the SSO callback", "/wenshu/ontology-manager/#/auth/callback?ticket=t"],
    ["the old workbench callback", "/wenshu/#/auth/callback?ticket=t"],
    ["a non-string value", ["/wenshu/"]],
  ])("rejects %s", (_name, value) => {
    expect(safeRedirect(value, prefixed, origin)).toBeNull();
  });

  it("a root deployment allows only / and /ontology-manager/", () => {
    expect(safeRedirect("/#/chat", root, origin)).toBe("/#/chat");
    expect(safeRedirect("/ontology-manager/#/data", root, origin)).toBe("/#/browser/data");
    expect(safeRedirect("/wenshu/#/chat", root, origin)).toBeNull();
    expect(safeRedirect("/api/chat", root, origin)).toBeNull();
  });
});

describe("login page address", () => {
  it("encodes the redirect once with URLSearchParams", () => {
    const location = loginLocation(prefixed, "/wenshu/#/chat?x=1&y=2");
    expect(location).toBe("/wenshu/#/login?redirect=%2Fwenshu%2F%23%2Fchat%3Fx%3D1%26y%3D2");
    const query = new URLSearchParams(location.split("?")[1]);
    expect(query.get("redirect")).toBe("/wenshu/#/chat?x=1&y=2");
    expect(loginLocation(prefixed)).toBe("/wenshu/#/login");
  });

  it("classifies the Manager's platform pages by exact hash route", () => {
    expect(standalonePage("#/login?redirect=x")).toBe("login");
    expect(standalonePage("#/auth/callback?ticket=t")).toBe("callback");
    expect(standalonePage("#/super-admin")).toBe("super-admin");
    expect(standalonePage("#/playground")).toBeNull();
    expect(standalonePage("#/login/extra")).toBeNull();
    expect(standalonePage("")).toBeNull();
  });
});
