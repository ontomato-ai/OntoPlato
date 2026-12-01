import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPlatformAuth } from "../client";
import { API_KEY_STORAGE_KEY, getToken, setApiKey, setToken, TOKEN_KEY } from "../storage";
import { startSessionWatcher } from "../watcher";

let stop: (() => void) | null = null;
const replace = vi.fn();
const reload = vi.fn();

function visibility(state: "visible" | "hidden") {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
}

function start() {
  stop = startSessionWatcher(createPlatformAuth("/wenshu/api"));
}

/** Another tab changed storage: the browser has already applied it here and fires the event. */
function otherTab(key: string, value: string | null) {
  if (value === null) localStorage.removeItem(key);
  else localStorage.setItem(key, value);
  window.dispatchEvent(new StorageEvent("storage", { key, newValue: value }));
}

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, "", "/wenshu/#/chat");
  vi.spyOn(window.location, "replace").mockImplementation(replace);
  vi.spyOn(window.location, "reload").mockImplementation(reload);
  replace.mockReset();
  reload.mockReset();
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
});

afterEach(() => {
  stop?.();
  stop = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe.each([TOKEN_KEY, API_KEY_STORAGE_KEY])("cross-tab replacement of %s", (key) => {
  it.each(["visible", "hidden", "focus"] as const)(
    "rebuilds a %s page before exposing another credential's data",
    (mode) => {
      visibility(mode === "visible" ? "visible" : "hidden");
      localStorage.setItem(key, "domain-a-credential");
      start();
      otherTab(key, "domain-b-credential");
      if (mode !== "visible") {
        expect(reload).not.toHaveBeenCalled();
        visibility("visible");
        if (mode === "focus") window.dispatchEvent(new Event("focus"));
        else document.dispatchEvent(new Event("visibilitychange"));
      }
      expect(reload).toHaveBeenCalledOnce();
    }
  );
});

it("keeps tk precedence and reloads when removing tk exposes a different domain's key", () => {
  visibility("visible");
  setToken("domain-a-token");
  setApiKey("domain-a-key");
  start();
  otherTab(API_KEY_STORAGE_KEY, "domain-b-key");
  expect(reload).not.toHaveBeenCalled();
  otherTab(TOKEN_KEY, null);
  expect(reload).toHaveBeenCalledOnce();
});

describe("logout in another tab", () => {
  it("a visible page goes to the login page with itself as redirect", () => {
    visibility("visible");
    setToken("token-a");
    start();
    otherTab(TOKEN_KEY, null);
    const target = new URL(window.location.href);
    expect(target.pathname).toBe("/wenshu/");
    expect(new URLSearchParams(target.hash.split("?")[1]).get("redirect")).toBe("/wenshu/#/chat");
  });

  it("a hidden page waits until visible and re-checks storage first", () => {
    visibility("hidden");
    setToken("token-a");
    start();
    otherTab(TOKEN_KEY, null);
    expect(replace).not.toHaveBeenCalled();
    visibility("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(reload).toHaveBeenCalledOnce();
  });

  it("a hidden page whose tab signed in again meanwhile is rebuilt instead of logged out", () => {
    visibility("hidden");
    setToken("token-a");
    start();
    otherTab(TOKEN_KEY, null);
    otherTab(TOKEN_KEY, "token-b");
    visibility("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(replace).not.toHaveBeenCalled();
    expect(reload).toHaveBeenCalledOnce();
    expect(getToken()).toBe("token-b");
  });
});
