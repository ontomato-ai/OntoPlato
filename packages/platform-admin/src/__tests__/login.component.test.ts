import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LoginOutcome, PlatformAuth, PublicAuthProviders } from "@ontomato/platform-auth";
import LoginPage from "../sign-in/LoginPage.vue";
import { getLastDomain, rememberLastDomain } from "../sign-in/last-domain";
import { platformAdminI18n, mountInApp } from "./harness";
import { applySiteTabAppearance, resetSiteTabAppearanceStateForTest } from "../site-appearance";

const login = vi.fn<Parameters<PlatformAuth["login"]>, Promise<LoginOutcome>>();
const completeSignIn = vi.fn(async () => {});
const getAuthProviders = vi.fn<Parameters<PlatformAuth["getAuthProviders"]>, Promise<PublicAuthProviders>>();
const auth = {
  pages: { root: "/wenshu/", legacyManager: "/wenshu/ontology-manager/" },
  login,
  completeSignIn,
  getAuthProviders,
} as unknown as PlatformAuth;

const emptyProviders: PublicAuthProviders = { hasPasswordPlugin: false, redirectProviders: [] };
const i18n = platformAdminI18n("en");

const domainA = { id: "domain-a", name: "Domain A" };
const domainB = { id: "domain-b", name: "Domain B" };
const domainC = { id: "domain-c", name: "Domain C" };
async function setInput(root: Element, selector: string, value: string) {
  const input = root.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event("input"));
  await flushPromises();
}

/** 像平台应用那样挂载登录页（宿主与企业上下文装在应用上）。 */
function mountLogin(hash = "#/login") {
  window.history.replaceState(null, "", `/wenshu/ontology-manager/${hash}`);
  document.body.innerHTML = '<div id="app"></div>';
  mountInApp(LoginPage, {}, { i18n, auth });
  return document.querySelector("#app")!;
}

/** 填写并提交登录表单。 */
async function submitLogin(user: string, beforeSubmit?: (root: Element) => Promise<void>, hash = "#/login") {
  const root = mountLogin(hash);
  await setInput(root, 'input[type="text"]', user);
  await setInput(root, 'input[type="password"]', "password");
  await beforeSubmit?.(root);
  root.querySelector("form")!.dispatchEvent(new Event("submit"));
  await flushPromises();
  return { root };
}

const domainChoices = (root: Element) =>
  [...root.querySelectorAll(".domain-options button")].map((button) => button.textContent?.trim());
const submittedDomains = () => login.mock.calls.map((call) => call[2]);

beforeEach(() => {
  vi.clearAllMocks();
  resetSiteTabAppearanceStateForTest();
  document.title = "OntoPlato";
  document.head.innerHTML = '<link rel="icon" type="image/svg+xml" href="./ontoplato-mark.svg" />';
  login.mockReset();
  getAuthProviders.mockReset();
  getAuthProviders.mockResolvedValue(emptyProviders);
  localStorage.clear();
});
afterEach(() => {
  (document.querySelector("#app") as (Element & { __vue_app__?: { unmount(): void } }) | null)?.__vue_app__?.unmount();
  resetSiteTabAppearanceStateForTest();
  vi.restoreAllMocks();
});

describe("platform login page", () => {
  it("keeps exactly the original form elements with no plugin or with only a password plugin", async () => {
    for (const providers of [emptyProviders, { hasPasswordPlugin: true, redirectProviders: [] }]) {
      getAuthProviders.mockResolvedValueOnce(providers);
      const root = mountLogin();
      await flushPromises();
      expect(getAuthProviders).toHaveBeenCalledWith(expect.any(AbortSignal));
      expect(root.querySelector(".login-divider")).toBeNull();
      expect(root.querySelector(".redirect-providers")).toBeNull();
      expect([...root.querySelector("form")!.children].map((element) => element.className)).toEqual([
        "form-group",
        "form-group",
        "login-button",
      ]);
      (document.querySelector("#app") as Element & { __vue_app__?: { unmount(): void } }).__vue_app__?.unmount();
      document.body.innerHTML = "";
    }
  });

  it("silently keeps the original form when provider loading itself fails", async () => {
    getAuthProviders.mockRejectedValueOnce(new Error("offline"));
    const root = mountLogin();
    await flushPromises();
    expect(root.querySelector(".login-divider")).toBeNull();
    expect(root.querySelector(".redirect-providers")).toBeNull();
    expect(root.querySelector(".error-message")).toBeNull();
  });

  it("shows safe redirect provider buttons, localizes their labels and opens the entry with a validated redirect", async () => {
    getAuthProviders.mockResolvedValue({
      hasPasswordPlugin: true,
      redirectProviders: [
        {
          id: "campus-cas",
          displayName: { en: "Campus CAS" },
          buttonLabel: { "zh-CN": "使用校园 CAS 登录", en: "Sign in with Campus CAS" },
          icon: { type: "builtin", name: "shield", dataUrl: null },
          entryUrl: "/identity-plugins/campus-cas/login",
          supportsRedirectParam: true,
        },
      ],
    });
    const assign = vi.spyOn(window.location, "assign").mockImplementation(() => {});
    const root = mountLogin(`#/login?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    await flushPromises();
    const button = root.querySelector<HTMLButtonElement>(".redirect-provider-button")!;
    expect(button.textContent).toContain("Sign in with Campus CAS");
    expect(button.querySelector("svg")).not.toBeNull();
    expect(root.querySelector(".login-divider")?.textContent).toContain("Or continue with");
    button.click();
    expect(assign).toHaveBeenCalledWith(
      `/identity-plugins/campus-cas/login?redirect=${encodeURIComponent("/wenshu/#/chat")}`
    );
  });

  it("does not navigate for an unsafe entryUrl and does not forward an unsafe redirect", async () => {
    const providers = [
      {
        id: "bad-entry",
        displayName: { en: "Bad entry" },
        buttonLabel: { en: "Bad entry" },
        icon: null,
        entryUrl: "//evil.example/login",
        supportsRedirectParam: true,
      },
      {
        id: "bad-redirect",
        displayName: { en: "Valid entry" },
        buttonLabel: { en: "Valid entry" },
        icon: null,
        entryUrl: "/identity-plugins/valid/login",
        supportsRedirectParam: true,
      },
    ];
    getAuthProviders.mockResolvedValue({ hasPasswordPlugin: false, redirectProviders: providers });
    const assign = vi.spyOn(window.location, "assign").mockImplementation(() => {});
    const root = mountLogin(`#/login?redirect=${encodeURIComponent("https://evil.example/")}`);
    await flushPromises();
    const buttons = root.querySelectorAll<HTMLButtonElement>(".redirect-provider-button");
    buttons[0].click();
    expect(assign).not.toHaveBeenCalled();
    buttons[1].click();
    expect(assign).toHaveBeenCalledWith("/identity-plugins/valid/login");
  });

  it("renders only whitelisted builtin icons and tightly validated raster data URLs", async () => {
    const raster = `data:image/png;base64,${"a".repeat(24)}`;
    getAuthProviders.mockResolvedValue({
      hasPasswordPlugin: false,
      redirectProviders: [
        { id: "raster", displayName: {}, buttonLabel: { "zh-CN": "中文按钮" }, icon: { type: "dataUrl", dataUrl: raster }, entryUrl: "/ok", supportsRedirectParam: false },
        { id: "svg", displayName: {}, buttonLabel: {}, icon: { type: "dataUrl", dataUrl: "data:image/svg+xml;base64,aaaa" }, entryUrl: "/ok", supportsRedirectParam: false },
        { id: "unknown", displayName: {}, buttonLabel: {}, icon: { type: "builtin", name: "custom" }, entryUrl: "/ok", supportsRedirectParam: false },
      ],
    });
    const root = mountLogin();
    await flushPromises();
    const buttons = root.querySelectorAll<HTMLButtonElement>(".redirect-provider-button");
    expect(buttons).toHaveLength(3);
    expect(buttons[0].textContent).toContain("中文按钮");
    expect(buttons[0].querySelector("img")?.getAttribute("src")).toBe(raster);
    expect(buttons[1].querySelector("img")).toBeNull();
    expect(buttons[1].querySelector("svg")).toBeNull();
    expect(buttons[2].querySelector("svg")).toBeNull();
  });

  it("hides redirect providers in the domain-choice state", async () => {
    getAuthProviders.mockResolvedValue({
      hasPasswordPlugin: false,
      redirectProviders: [
        { id: "campus-cas", displayName: {}, buttonLabel: { en: "Campus CAS" }, icon: null, entryUrl: "/cas", supportsRedirectParam: false },
      ],
    });
    login.mockResolvedValueOnce({ status: "chooseDomain", domains: [domainA, domainB] });
    const page = await submitLogin("alice");
    expect(page.root.querySelector(".redirect-provider-button")).toBeNull();
    expect(domainChoices(page.root)).toEqual(["Domain A", "Domain B"]);
  });

  it("chooses a domain after the password is verified, then lands through the platform with the page redirect", async () => {
    login.mockResolvedValueOnce({ status: "chooseDomain", domains: [domainA, domainB] }).mockResolvedValue({ status: "signedIn" });
    const page = await submitLogin("alice", undefined, `#/login?redirect=${encodeURIComponent("/wenshu/#/chat")}`);
    expect(page.root.querySelector("form")).toBeNull();
    expect(domainChoices(page.root)).toEqual(["Domain A", "Domain B"]);
    page.root.querySelectorAll<HTMLButtonElement>(".domain-options button")[1].click();
    await flushPromises();
    expect(login).toHaveBeenLastCalledWith("alice", "password", "domain-b", expect.any(AbortSignal));
    expect(completeSignIn).toHaveBeenCalledWith("/wenshu/#/chat", expect.any(AbortSignal));
    expect(getLastDomain("alice")).toEqual(domainB);
  });

  it("enters the remembered domain next time", async () => {
    rememberLastDomain("alice", domainB);
    login.mockResolvedValue({ status: "signedIn" });
    await submitLogin("alice", async (root) => {
      expect(root.querySelector(".domain-hint")?.textContent).toContain("Domain B");
    });
    expect(submittedDomains()).toEqual(["domain-b"]);
    expect(completeSignIn).toHaveBeenCalledWith(null, expect.any(AbortSignal));
  });

  it("enters the only available domain without showing the choice", async () => {
    login.mockResolvedValueOnce({ status: "chooseDomain", domains: [domainA] }).mockResolvedValueOnce({ status: "signedIn" });
    await submitLogin("ldap-user");
    expect(submittedDomains()).toEqual([undefined, "domain-a"]);
    expect(getLastDomain("ldap-user")).toEqual(domainA);
  });

  it("forgets an unavailable remembered domain and returns to the choice", async () => {
    rememberLastDomain("alice", domainB);
    login.mockResolvedValueOnce({ status: "chooseDomain", domains: [domainA, domainC] });
    const page = await submitLogin("alice");
    expect(submittedDomains()).toEqual(["domain-b"]);
    expect(getLastDomain("alice")).toBeUndefined();
    expect(domainChoices(page.root)).toEqual(["Domain A", "Domain C"]);
  });

  it("going back from the domain choice discards the password", async () => {
    login.mockResolvedValueOnce({ status: "chooseDomain", domains: [domainA, domainB] });
    const page = await submitLogin("alice");
    page.root.querySelector<HTMLButtonElement>(".link-button")!.click();
    await flushPromises();
    expect(page.root.querySelector<HTMLInputElement>('input[type="password"]')!.value).toBe("");
    expect(page.root.querySelector<HTMLInputElement>('input[type="text"]')!.value).toBe("alice");
  });

  it("keeps the remembered domain and shows the server message when the password is rejected", async () => {
    rememberLastDomain("alice", domainB);
    login.mockResolvedValueOnce({ status: "failed", reason: "rejected", message: "Invalid credentials" });
    const page = await submitLogin("alice");
    expect(page.root.querySelector('[role="alert"]')?.textContent).toContain("Invalid credentials");
    expect(completeSignIn).not.toHaveBeenCalled();
    expect(getLastDomain("alice")).toEqual(domainB);
  });

  it("shows its own text for failures without a server message", async () => {
    login.mockResolvedValueOnce({ status: "failed", reason: "serverUnavailable" });
    const page = await submitLogin("alice");
    const alert = page.root.querySelector('[role="alert"]');
    expect(alert).not.toBeNull();
    expect(alert!.textContent?.trim()).not.toBe("");
  });

  it("permits a no-domain superAdmin login without remembering a domain", async () => {
    login.mockResolvedValueOnce({ status: "signedIn" });
    await submitLogin("superAdmin");
    expect(submittedDomains()).toEqual([undefined]);
    expect(completeSignIn).toHaveBeenCalledOnce();
    expect(localStorage.length).toBe(0);
  });

  it("renders localized subtitle and distinct field labels and placeholders in English and Chinese", async () => {
    const root = mountLogin();
    await flushPromises();
    expect(root.querySelector(".login-header p")?.textContent?.trim()).toBe(
      "OntoPlato · Ontology Intelligence Platform",
    );
    expect(root.querySelector('label[for="login-username"]')?.textContent?.trim()).toBe("Username");
    expect(root.querySelector<HTMLInputElement>("#login-username")?.placeholder).toBe("Please enter username");
    expect(root.querySelector('label[for="login-password"]')?.textContent?.trim()).toBe("Password");
    expect(root.querySelector<HTMLInputElement>("#login-password")?.placeholder).toBe("Please enter password");

    i18n.global.locale.value = "zh-CN";
    await flushPromises();
    expect(root.querySelector(".login-header p")?.textContent?.trim()).toBe("OntoPlato · 企业级本体智能平台");
    expect(root.querySelector('label[for="login-username"]')?.textContent?.trim()).toBe("用户名");
    expect(root.querySelector<HTMLInputElement>("#login-username")?.placeholder).toBe("请输入用户名");
    expect(root.querySelector('label[for="login-password"]')?.textContent?.trim()).toBe("密码");
    expect(root.querySelector<HTMLInputElement>("#login-password")?.placeholder).toBe("请输入密码");

    i18n.global.locale.value = "en";
  });

  it("uses the saved global appearance for the login header icon and product name", async () => {
    const icon = "data:image/png;base64,ZmF2aWNvbg==";
    applySiteTabAppearance({ title: "化脉·本体智能平台", favicon: icon });
    const root = mountLogin();
    await flushPromises();
    expect(root.querySelector(".login-header p")?.textContent?.trim()).toBe("化脉·本体智能平台");
    expect(root.querySelector(".login-brand-logo")?.getAttribute("src")).toBe(icon);
  });

  it("notes an unconfirmed server logout", async () => {
    const page = await submitLogin("x", undefined, "#/login?logout=unconfirmed");
    const note = page.root.querySelector('[role="status"]');
    expect(note).not.toBeNull();
    expect(note!.textContent?.trim()).not.toBe("");
  });
});
