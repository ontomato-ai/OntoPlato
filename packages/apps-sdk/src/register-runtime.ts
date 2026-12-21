import { registerPanelSdkCatalog, hasPanelSdkCatalog } from "@ontomato/panel-runtime/sdk-catalog";
import { SDK_UI_ENTRY_SPECIFIER } from "@ontomato/contracts/sdk-ui-map";
import elementComponents from "apps-sdk:element-components";
import SecretDeliveryDialog from "./base/SecretDeliveryDialog.vue";
import { baseComponents } from "./base-components";
import { componentFor, componentMeta, findComponentMeta, preloadCatalogueComponents } from "./catalogue-components";

export function installAppsSdkRuntime(): void {
  if (hasPanelSdkCatalog()) return;
  registerPanelSdkCatalog({
    componentFor,
    componentMeta,
    findComponentMeta,
    preloadCatalogueComponents,
    baseComponents,
    elementComponents,
    secretDeliveryDialog: SecretDeliveryDialog,
    officialModuleLoaders: {
      "@ontomato/sdk": () => import("./entries/sdk") as Promise<Record<string, unknown>>,
      [SDK_UI_ENTRY_SPECIFIER]: () => import("./entries/ui") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/base": () => import("./entries/base") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/graph": () => import("./entries/graph") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/chart": () => import("./entries/chart") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/markdown": () => import("./entries/markdown") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/form": () => import("./entries/form") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/code": () => import("./entries/code") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/preview": () => import("./entries/preview") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/chat": () => import("./entries/chat") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/gewu-modeling": () => import("./entries/gewu-modeling") as Promise<Record<string, unknown>>,
      "@ontomato/sdk/gewu-data-sync": () => import("./entries/gewu-data-sync") as Promise<Record<string, unknown>>,
    },
  });
}

installAppsSdkRuntime();
