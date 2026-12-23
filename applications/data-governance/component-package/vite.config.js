import { defineConfig } from "../ui/node_modules/vite/dist/node/index.js";
import vue from "../ui/node_modules/@vitejs/plugin-vue/dist/index.mjs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const uiSrc = path.resolve(__dirname, "../ui/src");

/**
 * Replace <a-tooltip> usages with lightweight native/inline wrapper at transform time
 * so original Vue SFCs bundle cleanly without pulling in ant-design-vue.
 */
function stripAntdTooltipPlugin() {
  return {
    name: "datagov-strip-antd-tooltip",
    enforce: "pre",
    transform(code, id) {
      if (!id.endsWith(".vue")) return null;
      if (!code.includes("a-tooltip") && !code.includes("a-button") && !code.includes("$t(")) return null;
      const next = code
        .replaceAll("<a-tooltip", "<dg-tooltip")
        .replaceAll("</a-tooltip>", "</dg-tooltip>")
        .replaceAll("<a-button", "<dg-button")
        .replaceAll("</a-button>", "</dg-button>")
        .replaceAll("$t(", "dgTranslate(")
        .replace("<script setup>", `<script setup>\nimport { t as dgTranslate } from "datagov-local-i18n";\nimport { DgTooltip, DgButton } from "datagov-local-controls";`);
      return { code: next, map: null };
    },
  };
}

export default defineConfig({
  plugins: [stripAntdTooltipPlugin(), vue()],
  resolve: {
    alias: {
      "datagov-local-controls": path.resolve(__dirname, "src/index.js"),
      "datagov-local-i18n": path.resolve(__dirname, "src/shims/i18n.js"),
      "@/i18n": path.resolve(__dirname, "src/shims/i18n.js"),
      "@ant-design/icons-vue": path.resolve(__dirname, "src/shims/icons.js"),
      "@": uiSrc,
    },
  },
  build: {
    outDir: path.resolve(__dirname, "dist"),
    emptyOutDir: true,
    cssCodeSplit: false,
    lib: {
      entry: path.resolve(__dirname, "src/index.js"),
      formats: ["es"],
      fileName: () => "index.mjs",
    },
    rollupOptions: {
      external: ["vue", "@ontomato/sdk/panel", /^@ontomato\/sdk\//],
      output: {
        assetFileNames: (assetInfo) => {
          if (assetInfo.name && assetInfo.name.endsWith(".css")) return "style.css";
          return "assets/[name]-[hash][extname]";
        },
      },
    },
  },
});
