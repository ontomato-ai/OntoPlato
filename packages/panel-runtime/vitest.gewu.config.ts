import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
// @ts-expect-error -- production ESM fusion adapter without generated declarations
import { adaptWorkbenchPanelRegistrySource } from "../../applications/data-governance/component-package/modeling/adapters/fusion-panels.mjs";

const fromHere = path => fileURLToPath(new URL(path, import.meta.url));
const ui = "../../applications/data-governance/ui/";
const fusionMetadata = fromHere("../../applications/data-governance/component-package/modeling/adapters/fusion-panels.mjs");
const fusionPanelRegistryPlugin = {
  name: "gewu-test-fusion-panel-registry",
  enforce: "pre" as const,
  transform(code: string, id: string) {
    const normalized = id.replaceAll("\\", "/").split("?")[0];
    if (!normalized.endsWith("/components/workbench/panelRegistry.js") || id.includes("?")) return null;
    return { code: adaptWorkbenchPanelRegistrySource(code, fusionMetadata), map: null };
  },
};

export default defineConfig({
  plugins: [fusionPanelRegistryPlugin, vue()],
  resolve: {
    alias: {
      "@": fromHere(ui + "src"),
      "vue": fromHere("./node_modules/vue/dist/vue.runtime.esm-bundler.js"),
      "ant-design-vue": fromHere(ui + "node_modules/ant-design-vue"),
      "@ant-design/icons-vue": fromHere(ui + "node_modules/@ant-design/icons-vue"),
      "@antv/x6": fromHere(ui + "node_modules/@antv/x6"),
      "@antv/x6-vue-shape": fromHere(ui + "node_modules/@antv/x6-vue-shape"),
    },
  },
  test: {
    environment: "happy-dom",
    server: { deps: { inline: ["@vue/test-utils"] } },
    include: [
      "src/core/__tests__/gewu-business-questions-r4.test.ts",
      "src/core/__tests__/gewu-workbench-fusion-panels-r6.test.ts",
    ],
  },
});
