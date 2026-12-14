import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPlatformAuth } from "../client";
import {
  getApiKey,
  getToken,
  getUserInfo,
  setApiKey,
  setToken,
  setUserInfo,
} from "../storage";

vi.mock("jsencrypt", () => ({
  default: class {
    setPublicKey() {}
    encrypt(value: string) {
      return `encrypted:${value}`;
    }
  },
}));

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function pending() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => (resolve = done));
  return { promise, resolve };
}

let auth: ReturnType<typeof createPlatformAuth>;
const fetchMock = vi.fn();
const replace = vi.fn();
const reload = vi.fn();

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, "", "/wenshu/#/admin/audit-log?page=2");
  fetchMock.mockReset();
  vi.stubGlobal("fetch", (url: string, init: Parameters<typeof fetch>[1]) => url.endsWith("/entry-cookie") ? Promise.resolve(new Response(null, { status: 204 })) : fetchMock(url, init));
  vi.spyOn(window.location, "replace").mockImplementation(replace);
  vi.spyOn(window.location, "reload").mockImplementation(reload);
  replace.mockReset();
  reload.mockReset();
  auth = createPlatformAuth("/wenshu/api");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const publicKeyResponse = (key = "instance-public-key") =>
  json({ success: true, code: 200, data: { publicKey: key, algorithm: "RSA/ECB/PKCS1Padding" } });

const requested = (index = 0) => {
  const [url, init] = fetchMock.mock.calls[index] as [string, NonNullable<Parameters<typeof fetch>[1]>];
  return { url: new URL(url), init, body: init.body ? JSON.parse(init.body as string) : undefined };
};

describe("sign-in requests go straight to the Java SSO endpoints", () => {
  it("fetches public authentication providers from sso/providers without credentials", async () => {
    const provider = {
      id: "campus-cas",
      displayName: { "zh-CN": "校园统一认证", en: "Campus CAS" },
      buttonLabel: { "zh-CN": "使用校园 CAS 登录", en: "Sign in with Campus CAS" },
      icon: { type: "builtin", name: "shield", dataUrl: null },
      entryUrl: "/identity-plugins/campus-cas/login",
      supportsRedirectParam: true,
    };
    fetchMock.mockResolvedValueOnce(json({
      success: true,
      data: { hasPasswordPlugin: true, redirectProviders: [provider] },
    }));
    await expect(auth.getAuthProviders()).resolves.toEqual({
      hasPasswordPlugin: true,
      redirectProviders: [provider],
    });
    expect(requested().url.pathname).toBe("/wenshu/api/data-query/sso/providers");
    expect(requested().init.method).toBe("GET");
    expect(requested().init.headers).not.toMatchObject({ tk: expect.anything() });
  });

  it("degrades public providers to the password-only shape on network, HTTP and format failures", async () => {
    const empty = { hasPasswordPlugin: false, redirectProviders: [] };
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await expect(auth.getAuthProviders()).resolves.toEqual(empty);
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 503 }));
    await expect(auth.getAuthProviders()).resolves.toEqual(empty);
    fetchMock.mockResolvedValueOnce(json({ success: true, data: { hasPasswordPlugin: true, redirectProviders: "bad" } }));
    await expect(auth.getAuthProviders()).resolves.toEqual(empty);
    fetchMock.mockResolvedValueOnce(new Response("not json"));
    await expect(auth.getAuthProviders()).resolves.toEqual(empty);
  });

  it("password login fetches P/api/data-query/sso/publicKey then posts encrypted body to doLogin", async () => {
    fetchMock
      .mockResolvedValueOnce(publicKeyResponse("pub-1"))
      .mockResolvedValueOnce(
        json({
          success: true,
          data: { requiresDomainSelection: false, tk: "token-a", user: { id: "u1", domainId: "domain-a" } },
        })
      );
    setApiKey("old-key");
    setUserInfo({ userId: "old-user" });
    await expect(auth.login("alice", "secret", "domain-a")).resolves.toEqual({ status: "signedIn" });
    expect(requested(0).url.pathname).toBe("/wenshu/api/data-query/sso/publicKey");
    expect(requested(0).init.method).toBe("GET");
    const { url, init, body } = requested(1);
    expect(url.pathname).toBe("/wenshu/api/data-query/sso/doLogin");
    expect(init.method).toBe("POST");
    expect(body).toEqual({ loginCode: "encrypted:alice", password: "encrypted:secret", domainId: "domain-a" });
    expect(getToken()).toBe("token-a");
    expect(getApiKey()).toBeNull();
    expect(getUserInfo()).toMatchObject({ userId: "u1", domainId: "domain-a" });
  });

  it("refreshes the public key and retries once when doLogin reports AUTH_KEY_EXPIRED", async () => {
    fetchMock
      .mockResolvedValueOnce(publicKeyResponse("stale-pub"))
      .mockResolvedValueOnce(json({ success: false, code: 409, data: "AUTH_KEY_EXPIRED", message: "key rotated" }))
      .mockResolvedValueOnce(publicKeyResponse("fresh-pub"))
      .mockResolvedValueOnce(
        json({
          success: true,
          data: { requiresDomainSelection: false, tk: "token-retried", user: { id: "u1", domainId: "domain-a" } },
        })
      );
    await expect(auth.login("alice", "secret", "domain-a")).resolves.toEqual({ status: "signedIn" });
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(requested(0).url.pathname).toBe("/wenshu/api/data-query/sso/publicKey");
    expect(requested(1).url.pathname).toBe("/wenshu/api/data-query/sso/doLogin");
    expect(requested(2).url.pathname).toBe("/wenshu/api/data-query/sso/publicKey");
    expect(requested(3).url.pathname).toBe("/wenshu/api/data-query/sso/doLogin");
    expect(getToken()).toBe("token-retried");
  });

  it("publishes the user before the token so another page reading the new token finds its user", async () => {
    fetchMock
      .mockResolvedValueOnce(publicKeyResponse())
      .mockResolvedValueOnce(
        json({ success: true, data: { requiresDomainSelection: false, tk: "token-b", user: { id: "u2" } } })
      );
    const order: string[] = [];
    const setItem = localStorage.setItem.bind(localStorage);
    vi.spyOn(localStorage, "setItem").mockImplementation((key, value) => {
      order.push(key);
      setItem(key, value);
    });
    await auth.login("bob", "secret");
    expect(order).toEqual(["data_agent_user", "data_agent_token"]);
  });

  it("a domain choice stores nothing until the user picks a domain", async () => {
    const domains = [{ id: "domain-a", name: "Domain A" }];
    fetchMock
      .mockResolvedValueOnce(publicKeyResponse())
      .mockResolvedValueOnce(json({ success: true, data: { requiresDomainSelection: true, domains } }));
    await expect(auth.login("ldap-user", "secret")).resolves.toEqual({ status: "chooseDomain", domains });
    expect(getToken()).toBeNull();
    expect(getUserInfo()).toBeNull();
  });

  it("maps failures to reasons and keeps the server's rejection message", async () => {
    fetchMock.mockResolvedValueOnce(publicKeyResponse()).mockResolvedValueOnce(new Response("", { status: 502 }));
    await expect(auth.login("a", "b")).resolves.toEqual({ status: "failed", reason: "serverUnavailable" });
    fetchMock
      .mockResolvedValueOnce(publicKeyResponse())
      .mockResolvedValueOnce(json({ success: false, message: "Invalid credentials" }));
    await expect(auth.login("a", "b")).resolves.toEqual({
      status: "failed",
      reason: "rejected",
      message: "Invalid credentials",
    });
    fetchMock.mockResolvedValueOnce(publicKeyResponse()).mockResolvedValueOnce(new Response("not json"));
    await expect(auth.login("a", "b")).resolves.toEqual({ status: "failed", reason: "badResponse" });
  });

  it("forwards Accept-Language from locale option and keeps localized messages on non-2xx JSON errors", async () => {
    let activeLocale = "zh-CN";
    const localizedAuth = createPlatformAuth("/wenshu/api", { locale: () => activeLocale });

    fetchMock
      .mockResolvedValueOnce(publicKeyResponse())
      .mockResolvedValueOnce(json({ success: false, code: "ACCOUNT_DISABLED", message: "该账号已停用或已删除。" }, 403));
    await expect(localizedAuth.login("bob", "secret")).resolves.toEqual({
      status: "failed",
      reason: "rejected",
      message: "该账号已停用或已删除。",
    });
    expect((requested(0).init.headers as Record<string, string>)["Accept-Language"]).toBe("zh-CN");
    expect((requested(1).init.headers as Record<string, string>)["Accept-Language"]).toBe("zh-CN");

    activeLocale = "en";
    fetchMock.mockResolvedValueOnce(
      json({ success: false, code: 401, message: "Sign-in ticket is invalid or expired. Please sign in again." }, 401)
    );
    await expect(localizedAuth.loginWithTicket("expired-ticket")).resolves.toEqual({
      status: "failed",
      reason: "rejected",
      message: "Sign-in ticket is invalid or expired. Please sign in again.",
    });
    expect((requested(2).init.headers as Record<string, string>)["Accept-Language"]).toBe("en");
  });

  it("a cancelled sign-in never writes a credential", async () => {
    const response = pending();
    fetchMock.mockResolvedValueOnce(publicKeyResponse()).mockReturnValueOnce(response.promise);
    const controller = new AbortController();
    const login = auth.login("alice", "secret", undefined, controller.signal);
    controller.abort();
    response.resolve(json({ success: true, data: { requiresDomainSelection: false, tk: "late", user: null } }));
    await expect(login).resolves.toEqual({ status: "cancelled" });
    expect(getToken()).toBeNull();
  });

  it("a ticket is exchanged once with {ticket} and needs a complete user", async () => {
    fetchMock.mockResolvedValueOnce(
      json({ success: true, data: { requiresDomainSelection: false, tk: "tk-t", user: { id: "u1", loginCode: "alice" } } })
    );
    await expect(auth.loginWithTicket("ticket-1", new AbortController().signal)).resolves.toEqual({ status: "signedIn" });
    expect(requested().url.pathname).toBe("/wenshu/api/data-query/sso/verifyTicket");
    expect(requested().body).toEqual({ ticket: "ticket-1" });
    expect(getToken()).toBe("tk-t");

    localStorage.clear();
    fetchMock.mockResolvedValueOnce(json({ success: true, data: { requiresDomainSelection: false, tk: "x", user: { id: "u1" } } }));
    await expect(auth.loginWithTicket("ticket-3")).resolves.toMatchObject({ status: "failed" });
    expect(getToken()).toBeNull();
  });

  it("returns a domain choice with its one-time selection ticket, then redeems it with the chosen domain", async () => {
    const domains = [{ id: "domain-a", name: "Domain A" }, { id: "domain-b", name: "Domain B" }];
    fetchMock.mockResolvedValueOnce(
      json({ success: true, data: { requiresDomainSelection: true, domains, selectionTicket: "selection-1" } })
    );
    await expect(auth.loginWithTicket("ticket-2")).resolves.toEqual({
      status: "chooseDomain",
      domains,
      selectionTicket: "selection-1",
    });
    expect(requested().body).toEqual({ ticket: "ticket-2" });
    expect(getToken()).toBeNull();

    fetchMock.mockResolvedValueOnce(
      json({ success: true, data: { requiresDomainSelection: false, tk: "tk-domain", user: { id: "u1", loginCode: "alice" } } })
    );
    await expect(auth.loginWithTicket("selection-1", "domain-b", new AbortController().signal)).resolves.toEqual({ status: "signedIn" });
    expect(requested(1).body).toEqual({ ticket: "selection-1", domainId: "domain-b" });
    expect(getToken()).toBe("tk-domain");
  });

  it("rejects a malformed domain-selection response instead of publishing a choice without its selection ticket", async () => {
    fetchMock.mockResolvedValueOnce(
      json({ success: true, data: { requiresDomainSelection: true, domains: [{ id: "a", name: "A" }] } })
    );
    await expect(auth.loginWithTicket("ticket-4")).resolves.toEqual({ status: "failed", reason: "badResponse" });
    expect(getToken()).toBeNull();
  });
});

describe("session verification stays bound to its credential", () => {
  it("verify posts {tk} and refreshes the user from the payload", async () => {
    setToken("token-a");
    setUserInfo({ userId: "stale", domainId: "stale" });
    fetchMock.mockResolvedValue(json({ success: true, data: { userId: "u1", domainId: "domain-a" } }));
    await expect(auth.verifySession()).resolves.toBe("valid");
    expect(requested().url.pathname).toBe("/wenshu/api/data-query/sso/verify");
    expect(requested().body).toEqual({ tk: "token-a" });
    expect(getUserInfo()).toMatchObject({ userId: "u1", domainId: "domain-a" });
  });

  it("401 is invalid, 5xx and network failures are unreachable", async () => {
    setToken("token-a");
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 401 }));
    await expect(auth.verifySession()).resolves.toBe("invalid");
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 503 }));
    await expect(auth.verifySession()).resolves.toBe("unreachable");
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await expect(auth.verifySession()).resolves.toBe("unreachable");
  });

  it("an old verification finishing after a new sign-in does not overwrite the new identity", async () => {
    const old = pending();
    fetchMock
      .mockReturnValueOnce(old.promise)
      .mockResolvedValueOnce(json({ success: true, data: { userId: "u1", domainId: "domain-b" } }));
    setToken("token-a");
    const oldVerify = auth.verifySessionOnce();
    setToken("token-b");
    await expect(auth.verifySessionOnce()).resolves.toBe("valid");
    old.resolve(json({ success: true, data: { userId: "u1", domainId: "domain-a" } }));
    await expect(oldVerify).resolves.toBe("unreachable");
    expect(getUserInfo()?.domainId).toBe("domain-b");
  });

  it("an API Key verification does not overwrite a token identity published meanwhile", async () => {
    const old = pending();
    fetchMock.mockReturnValue(old.promise);
    setApiKey("domain-a-key");
    const verification = auth.fetchUserByApiKey();
    setToken("domain-b-token");
    setUserInfo({ userId: "user", domainId: "domain-b" });
    old.resolve(json({ success: true, data: { userId: "user", domainId: "domain-a" } }));
    await expect(verification).resolves.toBe(false);
    expect(requested().body).toEqual({ tk: "domain-a-key" });
    expect(getUserInfo()?.domainId).toBe("domain-b");
  });
});

describe("logout", () => {
  it("revokes the token with the tk header only, never in the URL, and clears all three items", async () => {
    setToken("token-a");
    setApiKey("key-a");
    setUserInfo({ userId: "u1" });
    fetchMock.mockResolvedValue(json({ success: true }));
    await expect(auth.logout()).resolves.toEqual({ serverConfirmed: true });
    const { url, init } = requested();
    expect(url.pathname).toBe("/wenshu/api/data-query/sso/logout");
    expect(url.search).toBe("");
    expect(init.headers).toMatchObject({ tk: "token-a" });
    expect([getToken(), getApiKey(), getUserInfo()]).toEqual([null, null, null]);
  });

  it("offline: clears locally but reports that the server did not confirm", async () => {
    setToken("token-a");
    fetchMock.mockRejectedValue(new TypeError("offline"));
    await expect(auth.logout()).resolves.toEqual({ serverConfirmed: false });
    expect(getToken()).toBeNull();
  });

  it("a new sign-in during the old logout keeps the new identity", async () => {
    const old = pending();
    fetchMock.mockReturnValue(old.promise);
    setToken("token-a");
    const logout = auth.logout();
    setToken("token-b");
    old.resolve(json({ success: true }));
    await logout;
    expect(getToken()).toBe("token-b");
  });

  it("an API Key session only clears local state and revokes nothing", async () => {
    setApiKey("service-key");
    await expect(auth.logout()).resolves.toEqual({ serverConfirmed: true });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(getApiKey()).toBeNull();
  });
});

describe("expiry exit", () => {
  it("a late 401 for a replaced credential does not clear the new sign-in or navigate", () => {
    setToken("token-b");
    expect(auth.expire("token-a")).toBe(false);
    expect(getToken()).toBe("token-b");
    expect(replace).not.toHaveBeenCalled();
  });

  it("the current credential's failure clears it and opens the login page with this page as redirect", () => {
    setToken("token-a");
    setUserInfo({ userId: "u1" });
    expect(auth.expire("token-a")).toBe(true);
    expect([getToken(), getUserInfo()]).toEqual([null, null]);
    const target = new URL(window.location.href);
    expect(target.pathname).toBe("/wenshu/");
    expect(target.hash.startsWith("#/login?")).toBe(true);
    expect(new URLSearchParams(target.hash.split("?")[1]).get("redirect")).toBe("/wenshu/#/admin/audit-log?page=2");
  });

  it("on a Manager page the login page is the same document: the address changes and the page reloads", () => {
    window.history.replaceState(null, "", "/wenshu/#/ontology/assets/metrics");
    setToken("token-a");
    auth.expire();
    expect(replace).not.toHaveBeenCalled();
    expect(reload).toHaveBeenCalledOnce();
    expect(window.location.hash).toBe(`#/login?redirect=${encodeURIComponent("/wenshu/#/ontology/assets/metrics")}`);
  });

  it("already on the login page it only clears", () => {
    window.history.replaceState(null, "", "/wenshu/#/login");
    setToken("token-a");
    auth.expire();
    expect(getToken()).toBeNull();
    expect(replace).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  it("treats an empty string credential as unauthenticated and navigates once across concurrent calls", () => {
    window.history.replaceState(null, "", "/wenshu/?lang=zh#/applications/app-1");
    expect(auth.expire("")).toBe(true);
    expect(auth.expire(null)).toBe(false);
    expect(auth.expire()).toBe(false);
    expect(replace).toHaveBeenCalledOnce();
    const target = new URL(replace.mock.calls[0][0] as string);
    expect(target.pathname).toBe("/wenshu/");
    expect(target.hash.startsWith("#/login?redirect=")).toBe(true);
    expect(new URLSearchParams(target.hash.split("?")[1]).get("redirect")).toBe(
      "/wenshu/?lang=zh#/applications/app-1"
    );
  });

  it("concurrent null 401s (AUTH_REQUIRED) only navigate once", () => {
    window.history.replaceState(null, "", "/wenshu/?lang=zh#/home");
    expect(auth.expire(null)).toBe(true);
    expect(auth.expire(null)).toBe(false);
    expect(replace).toHaveBeenCalledOnce();
  });
});

describe("landing after sign-in", () => {
  it("superAdmin always lands on the Manager super-admin page, overriding a business redirect", () => {
    setUserInfo({ userId: "root", roles: ["superAdmin"] });
    expect(auth.landing("/wenshu/#/chat")).toBe("/wenshu/#/super-admin");
    expect(auth.landing(null)).toBe("/wenshu/#/super-admin");
  });

  it("a domain user lands on a validated redirect or the platform root", () => {
    setUserInfo({ userId: "u1", domainId: "a", roles: ["superAdmin"] });
    expect(auth.landing("/wenshu/ontology-manager/#/data")).toBe("/wenshu/#/browser/data");
    expect(auth.landing("https://evil.test/")).toBe("/wenshu/#/");
    expect(auth.landing(undefined)).toBe("/wenshu/#/");
  });

  it("completeSignIn sets the entry cookie with the new credential and gives up when the credential changed meanwhile", async () => {
    setToken("token-a");
    const cookie = pending();
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReturnValue(cookie.promise);
    const done = auth.completeSignIn("/wenshu/#/chat");
    await Promise.resolve();
    expect(requested().url.pathname).toBe("/wenshu/api/data-query/platform/applications/entry-cookie");
    expect(requested().init.headers).toMatchObject({ tk: "token-a" });
    setToken("token-b");
    cookie.resolve(new Response(null, { status: 204 }));
    await done;
    expect(replace).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });
});

describe("sign out", () => {
  it("leaves for the login page; an unconfirmed server logout is noted for the login page", async () => {
    window.history.replaceState(null, "", "/wenshu/#/chat");
    setToken("token-a");
    fetchMock.mockResolvedValueOnce(json({ success: true }));
    await auth.signOut();
    expect(new URL(window.location.href).hash).toBe("#/login");

    setToken("token-b");
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await auth.signOut();
    expect(new URL(window.location.href).hash).toBe("#/login?logout=unconfirmed");
    expect(getToken()).toBeNull();
  });
});
