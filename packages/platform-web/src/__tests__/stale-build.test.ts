import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ElNotification } from "element-plus";
import { evaluatePanelModule, PanelMountCancelledError } from "@ontomato/panel-runtime";
import { isStaleBuildPreloadError, reloadOnStaleBuild } from "../stale-build";

vi.mock("@ontomato/platform-core/i18n", () => ({ t: (key: string) => key }));

let stop: () => void;
beforeEach(() => {
  document.body.innerHTML = '<div id="app"></div>';
  vi.spyOn(window.location, "reload").mockImplementation(() => {});
  stop = reloadOnStaleBuild();
});

afterEach(() => {
  stop();
  ElNotification.closeAll();
  document.body.innerHTML = "";
  sessionStorage.clear();
  vi.restoreAllMocks();
});

function failLazyImport(payload?: unknown) {
  const event = new Event("vite:preloadError", { cancelable: true }) as Event & { payload?: unknown };
  if (arguments.length > 0) event.payload = payload;
  window.dispatchEvent(event);
  return event;
}

it("preserves the mounted conversation and allows a manual reload after a real asset preload fails", () => {
  const root = document.getElementById("app")!;
  root.setAttribute("data-v-app", "");
  root.innerHTML = '<textarea></textarea>';
  const draft = root.querySelector("textarea")!;
  draft.value = "Follow-up question";

  const chunkError = new TypeError("Failed to fetch dynamically imported module: https://example.com/assets/chunk.js");
  expect(failLazyImport(chunkError).defaultPrevented).toBe(false);
  failLazyImport(new Error("Unable to preload CSS for assets/chunk.css"));
  expect(window.location.reload).not.toHaveBeenCalled();
  expect(root.querySelector("textarea")).toBe(draft);
  expect(draft.value).toBe("Follow-up question");
  expect(document.querySelectorAll('[role="alert"] button')).toHaveLength(1);

  document.querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
  expect(window.location.reload).toHaveBeenCalledOnce();
});

it("routes a panel script stale-asset failure through the same refresh notice", async () => {
  const root = document.getElementById("app")!;
  root.setAttribute("data-v-app", "");
  const detail = "Failed to fetch dynamically imported module: https://example.com/assets/preview-stale.js";

  await expect(evaluatePanelModule(`throw new TypeError(${JSON.stringify(detail)});`, {
    vue: {},
    "@ontomato/sdk/panel": {},
  })).rejects.toThrow(detail);

  expect(window.location.reload).not.toHaveBeenCalled();
  expect(document.querySelectorAll('[role="alert"] button')).toHaveLength(1);
  expect(document.querySelector('[role="alert"]')?.textContent).not.toContain(detail);
});

it("does not turn an ordinary panel script error into a refresh notice", async () => {
  const root = document.getElementById("app")!;
  root.setAttribute("data-v-app", "");

  await expect(evaluatePanelModule(`throw new ReferenceError("x is not defined");`, {
    vue: {},
    "@ontomato/sdk/panel": {},
  })).rejects.toThrow("x is not defined");

  expect(document.querySelectorAll('[role="alert"]')).toHaveLength(0);
  expect(window.location.reload).not.toHaveBeenCalled();
});

it("recovers automatically once when the entry has not mounted on a real preload failure", () => {
  const chunkError = new TypeError("Failed to fetch dynamically imported module: https://example.com/assets/entry.js");
  expect(failLazyImport(chunkError).defaultPrevented).toBe(true);
  expect(failLazyImport(chunkError).defaultPrevented).toBe(false);
  expect(window.location.reload).toHaveBeenCalledOnce();
});

it("ignores panel mount cancellations and non-asset runtime errors on vite:preloadError", () => {
  const root = document.getElementById("app")!;
  root.setAttribute("data-v-app", "");

  for (const nonAssetError of [
    new PanelMountCancelledError(),
    new Error("The panel was removed before its component mounted"),
    new TypeError("Cannot read properties of undefined (reading 'value')"),
    new ReferenceError("x is not defined"),
  ]) {
    expect(isStaleBuildPreloadError(nonAssetError)).toBe(false);
    expect(failLazyImport(nonAssetError).defaultPrevented).toBe(false);
  }
  expect(document.querySelectorAll('[role="alert"]')).toHaveLength(0);
  expect(window.location.reload).not.toHaveBeenCalled();

  // Even before `#app` mounts, a mount cancellation must not reload the page or consume the one-shot reload key.
  root.removeAttribute("data-v-app");
  expect(failLazyImport(new PanelMountCancelledError()).defaultPrevented).toBe(false);
  expect(window.location.reload).not.toHaveBeenCalled();
  expect(failLazyImport(new TypeError("Importing a module script failed.")).defaultPrevented).toBe(true);
  expect(window.location.reload).toHaveBeenCalledOnce();
});

it("recognizes stale-build preload failures across Chromium, Firefox, Safari, and Vite CSS preloaders", () => {
  for (const error of [
    new TypeError("Failed to fetch dynamically imported module: https://example.com/assets/a.js"),
    new TypeError("error loading dynamically imported module: https://example.com/assets/a.js"),
    new TypeError("Importing a module script failed."),
    new TypeError("Failed to fetch"),
    new TypeError("Load failed"),
    new TypeError("NetworkError when attempting to fetch resource."),
    new Error("Unable to preload CSS for assets/a.css"),
    new Error("Failed to load module script: Expected a JavaScript module script"),
  ]) {
    expect(isStaleBuildPreloadError(error)).toBe(true);
  }
  // A non-TypeError with generic message is not mistaken for a fetch transport error.
  expect(isStaleBuildPreloadError(new Error("Failed to fetch"))).toBe(false);
});
