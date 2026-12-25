import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";

const fromHere = path => fileURLToPath(new URL(path, import.meta.url));
const ui = "../../applications/data-governance/ui/";

export default defineConfig({
  plugins: [vue()],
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
    include: ["src/core/__tests__/gewu-business-questions-r4.test.ts"],
  },
});