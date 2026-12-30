import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
// @ts-expect-error -- production ESM fusion adapter without generated declarations
import { adaptWorkbenchPanelRegistrySource } from "../../applications/data-governance/component-package/modeling/adapters/fusion-panels.mjs";

const fromHere = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const ui = "../../applications/data-governance/ui/";
const fusionMetadata = fromHere("../../applications/data-governance/component-package/modeling/adapters/fusion-panels.mjs");
const fusionPanelRegistryPlugin = {
  name: "gewu-test-fusion-panel-registry",
  enforce: "pre" as const,
  // The unit-test job installs the workspace, not the standalone DataGov UI.
  // Resolve the two explicit vi.mock imports without loading their UI packages.
  resolveId(id: string) {
    if (id === "ant-design-vue" || id === "@ant-design/icons-vue") return id;
    return null;
  },
  transform(code: string, id: string) {
    const normalized = id.replaceAll("\\", "/").split("?")[0];
    if (normalized !== fromHere(ui + "src/components/workbench/panelRegistry.js").replaceAll("\\", "/") || id.includes("?")) return null;
    return { code: adaptWorkbenchPanelRegistrySource(code, fusionMetadata), map: null };
  },
};

export default defineConfig({
  plugins: [fusionPanelRegistryPlugin, vue()],
  resolve: {
    alias: {
      "@": fromHere(ui + "src"),
      "vue": fromHere("./node_modules/vue/dist/vue.runtime.esm-bundler.js"),
    },
  },
  test: {
    environment: "happy-dom",
    server: { deps: { inline: ["@vue/test-utils"] } },
  },
});
