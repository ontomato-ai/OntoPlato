import vue from "@vitejs/plugin-vue";
import { officePreviewStaticCopyPlugin } from "../agent-shell-ui/build/office-preview-static-copy.mjs";
import { elementComponents } from "./element-components.mjs";

/**
 * The browser-product plugin chain that renders workbench pages and panels. The host supplies its entry-recovery
 * plugin because apps-sdk cannot depend on platform-web without creating a package cycle; SDK-only plugins are appended.
 */
export function workbenchBrowserPlugins({ entryRecovery = null, additional = [] } = {}) {
  return [
    ...(entryRecovery ? [entryRecovery()] : []),
    vue(),
    officePreviewStaticCopyPlugin(),
    elementComponents(),
    ...additional,
  ];
}
