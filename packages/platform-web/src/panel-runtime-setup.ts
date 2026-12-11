import "@ontomato/apps-sdk/direct";
import { configurePanelRuntimeHost } from "@ontomato/panel-runtime/host-ports";
import { PageLoadingPlaceholder } from "@ontomato/platform-shell";
import ApplicationFrameHost from "./ApplicationFrameHost.vue";
import { applicationFrameHostKey } from "./application-frame-context";
import {
  confirmPanelIntent,
  expandDeclaredComposer,
  hostThemeMode,
  maybePlatformRouter,
  platformRouter,
  servePageComposer,
} from "./app-host";
import { canOpenEntry } from "./entry-access";
import { panelEntryInputs } from "./panel-entries";
import { panelNavigator } from "./panel-navigate";

export function configurePlatformPanelRuntime(): void {
  configurePanelRuntimeHost({
    router: () => platformRouter(),
    themeMode: () => hostThemeMode(),
    confirmPanelIntent: (...args) => confirmPanelIntent(...args),
    expandDeclaredComposer: (entry) => expandDeclaredComposer(entry),
    servePageComposer: (expand) => servePageComposer(expand),
    createNavigator: (router, beside) => panelNavigator(router, beside),
    canOpenEntry: (address) => canOpenEntry(address, maybePlatformRouter()),
    applicationPreviewFrame: {
      component: ApplicationFrameHost,
      hostKey: applicationFrameHostKey,
      loadingPlaceholder: PageLoadingPlaceholder,
      entryInputs: (use, frameState) => panelEntryInputs(use, frameState ?? {}),
    },
  });
}

configurePlatformPanelRuntime();
