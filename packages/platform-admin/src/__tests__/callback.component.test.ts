import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LoginOutcome, PlatformAuth } from "@ontomato/platform-auth";
import AuthCallbackPage from "../sign-in/AuthCallbackPage.vue";
import { platformAdminI18n, mountInApp } from "./harness";

const loginWithTicket = vi.fn<Parameters<PlatformAuth["loginWithTicket"]>, Promise<LoginOutcome>>();
const completeSignIn = vi.fn(async () => {});
const loginUrl = vi.fn((redirect: unknown) => `/wenshu/ontology-manager/#/login?redirect=${String(redirect)}`);
const auth = { pages: { root: "/wenshu/", legacyManager: "/wenshu/ontology-manager/" }, loginWithTicket, completeSignIn, loginUrl } as unknown as PlatformAuth;

function open(hash: string) {
  window.history.replaceState(null, "", `/wenshu/ontology-manager/${hash}`);
  document.body.innerHTML = '<div id="app"></div>';
  mountInApp(AuthCallbackPage, {}, { i18n: platformAdminI18n("en"), auth });
  return document.querySelector("#app")!;
}

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(() => {
  (document.querySelector("#app") as (Element & { __vue_app__?: { unmount(): void } }) | null)?.__vue_app__?.unmount();
  vi.restoreAllMocks();
});

describe("SSO callback page", () => {
  it("exchanges the ticket once, removes it from the address and lands like a password sign-in", async () => {
    loginWithTicket.mockResolvedValue({ status: "signedIn" });
    open(`#/auth/callback?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    await flushPromises();
    expect(loginWithTicket).toHaveBeenCalledOnce();
    expect(loginWithTicket).toHaveBeenCalledWith(null, expect.any(AbortSignal));
    expect(window.location.hash).toBe(`#/auth/callback?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    expect(completeSignIn).toHaveBeenCalledWith("/wenshu/#/chat", expect.any(AbortSignal));
  });

  it("a failed exchange removes the ticket, keeps no sign-in and offers the login page with the redirect", async () => {
    loginWithTicket.mockResolvedValue({ status: "failed", reason: "rejected", message: "Ticket expired" });
    const reload = vi.spyOn(window.location, "reload").mockImplementation(() => {});
    const root = open("#/auth/callback?ticket=t-2&redirect=%2Fwenshu%2F");
    await flushPromises();
    expect(window.location.hash).toBe("#/auth/callback?redirect=%2Fwenshu%2F");
    expect(root.querySelector('[role="alert"]')?.textContent).toContain("Ticket expired");
    expect(completeSignIn).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>(".auth-callback-back")!.click();
    expect(loginUrl).toHaveBeenCalledWith("/wenshu/");
    // 登录页与回调页同一文档：改地址后整页重新加载。
    expect(window.location.hash).toBe("#/login?redirect=/wenshu/");
    expect(reload).toHaveBeenCalledOnce();
  });

  it("ignores legacy URL tickets and only attempts browser handoff", async () => {
    loginWithTicket.mockResolvedValue({ status: "failed", reason: "rejected" });
    const root = open("#/auth/callback?ticket=a&ticket=b");
    await flushPromises();
    expect(loginWithTicket).toHaveBeenCalledWith(null, expect.any(AbortSignal));
    expect(window.location.hash).toBe("#/auth/callback");
    expect(root.querySelector('[role="alert"]')).not.toBeNull();
  });

  it("offers domain choices, keeps the selection ticket only in memory and redeems it with the chosen domain", async () => {
    const domains = [{ id: "domain-a", name: "Domain A" }, { id: "domain-b", name: "Domain B" }];
    loginWithTicket
      .mockResolvedValueOnce({ status: "chooseDomain", domains, selectionTicket: "selection-1" })
      .mockResolvedValueOnce({ status: "signedIn" });
    const root = open(`#/auth/callback?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    await flushPromises();

    expect(window.location.hash).toBe(`#/auth/callback?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    expect(window.location.hash).not.toContain("selection-1");
    expect([...root.querySelectorAll(".domain-options button")].map((button) => button.textContent?.trim())).toEqual([
      "Domain A",
      "Domain B",
    ]);
    expect(loginWithTicket).toHaveBeenNthCalledWith(1, null, expect.any(AbortSignal));

    root.querySelectorAll<HTMLButtonElement>(".domain-options button")[1].click();
    await flushPromises();
    expect(loginWithTicket).toHaveBeenNthCalledWith(2, "selection-1", "domain-b", expect.any(AbortSignal));
    expect(completeSignIn).toHaveBeenCalledWith("/wenshu/#/chat", expect.any(AbortSignal));
  });

  it.each([
    ["ACCOUNT_NOT_FOUND", "signIn.errorAccountNotFound"],
    ["ACCOUNT_DISABLED", "signIn.errorAccountDisabled"],
    ["BUILTIN_ACCOUNT_FORBIDDEN", "signIn.errorBuiltinAccountForbidden"],
    ["NO_AVAILABLE_DOMAIN", "signIn.errorNoAvailableDomain"],
    ["DOMAIN_NOT_AUTHORIZED", "signIn.errorDomainNotAuthorized"],
    ["CAPABILITY_DISABLED", "signIn.errorCapabilityDisabled"],
    ["UPSTREAM_UNAVAILABLE", "signIn.errorUpstreamUnavailable"],
  ])("maps whitelisted errorCode %s to local text, removes it and never exchanges a ticket", async (errorCode, key) => {
    const root = open(`#/auth/callback?errorCode=${errorCode}&redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    await flushPromises();
    expect(loginWithTicket).not.toHaveBeenCalled();
    expect(window.location.hash).toBe(`#/auth/callback?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    expect(root.querySelector('[role="alert"]')?.textContent).toContain(platformAdminI18n("en").global.t(key));
  });

  it("never renders an unknown errorCode or arbitrary URL text", async () => {
    const hostile = "ACCOUNT_DISABLED<script>alert(1)</script>";
    const root = open(`#/auth/callback?errorCode=${encodeURIComponent(hostile)}`);
    await flushPromises();
    const alert = root.querySelector('[role="alert"]');
    expect(window.location.hash).toBe("#/auth/callback");
    expect(alert?.textContent).toContain("Login failed");
    expect(alert?.textContent).not.toContain("script");
    expect(loginWithTicket).not.toHaveBeenCalled();
  });
});
