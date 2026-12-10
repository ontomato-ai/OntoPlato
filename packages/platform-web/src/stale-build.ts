import { ElButton, ElNotification } from "element-plus";
import { h } from "vue";
import { isPanelMountCancelledError } from "@ontomato/platform-shell";
import { t } from "@ontomato/platform-core/i18n";

const STALE_BUILD_RELOAD_KEY = "ontology_manager_stale_build_reload";

const ASSET_PRELOAD_MESSAGE_PATTERNS = [
  /^Unable to preload CSS for /i,
  /Failed to fetch dynamically imported module/i,
  /error loading dynamically imported module/i,
  /Importing a module script failed/i,
  /Failed to load module script/i,
  /Loading (?:CSS )?chunk .* failed/i,
];

const TRANSPORT_PRELOAD_MESSAGE_PATTERNS = [
  /^Failed to fetch$/i,
  /^Load failed$/i,
  /^NetworkError when attempting to fetch resource/i,
];

/**
 * Recognizes genuine chunk/CSS asset fetch failures emitted by Vite's preload helper after a new deployment replaces
 * hashed build artifacts. Normal panel unmount cancellations and runtime script errors are not stale-build failures.
 */
export function isStaleBuildPreloadError(payload: unknown): boolean {
  if (isPanelMountCancelledError(payload)) return false;
  const message = payload instanceof Error
    ? payload.message
    : typeof payload === "string"
      ? payload
      : "";
  if (!message) return false;
  if (ASSET_PRELOAD_MESSAGE_PATTERNS.some(pattern => pattern.test(message))) return true;
  if (payload instanceof TypeError && TRANSPORT_PRELOAD_MESSAGE_PATTERNS.some(pattern => pattern.test(message))) {
    return true;
  }
  return false;
}

export function reloadOnStaleBuild() {
  let noticeOpen = false;
  function handlePreloadError(event: Event) {
    const payload = (event as Event & { payload?: unknown }).payload;
    if (payload !== undefined && !isStaleBuildPreloadError(payload)) return;

    if (document.getElementById("app")?.hasAttribute("data-v-app")) {
      // A lazy component can fail while a conversation is running. Let the failure reach its caller and keep the page alive.
      if (noticeOpen) return;
      noticeOpen = true;
      ElNotification({
        type: "warning",
        title: t("assistant.loadFailed"),
        message: h(ElButton, { text: true, onClick: () => window.location.reload() }, () => t("common.refresh")),
        duration: 0,
        onClose: () => { noticeOpen = false; },
      });
      return;
    }

    // An entry that has not mounted can still recover automatically, once per build.
    const entry = import.meta.url;
    try {
      if (sessionStorage.getItem(STALE_BUILD_RELOAD_KEY) === entry) return;
      sessionStorage.setItem(STALE_BUILD_RELOAD_KEY, entry);
    } catch {
      return;
    }
    event.preventDefault();
    window.location.reload();
  }
  window.addEventListener("vite:preloadError", handlePreloadError);
  return () => window.removeEventListener("vite:preloadError", handlePreloadError);
}
