import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, searchForWorkspaceRoot } from "vite";
import { entryRecoveryPlugin } from "@ontomato/platform-web/entry-recovery";
import { workbenchBrowserPlugins } from "../node_modules/@ontomato/apps-sdk/workbench-web-plugins.mjs";

const webRoot = fileURLToPath(new URL(".", import.meta.url));
// 带代码的面板在平台页面里直接运行，用的是 SDK 源码：它要按本产品的版本取组件和外观，build:sdk 给面板隔离框打包时也是同一份。
const editionSource = fileURLToPath(new URL("./src/sdk-edition.ts", import.meta.url));

// 网页产物输出到仓根 dist/web：Node 生产服务从产品根的 dist/web 提供静态页面。
export default defineConfig(async ({ command, mode }) => {
  const env = { ...loadEnv(mode, fileURLToPath(new URL("../../../", import.meta.url)), ""), ...process.env };
  const prefix = env.PUBLIC_BASE_PATH || "";
  return {
  base: command === "serve" ? `${prefix}/` : "./",
  plugins: await workbenchBrowserPlugins(editionSource, { entryRecovery: entryRecoveryPlugin }),
  root: webRoot,
  // 公共包经 ../ontomato 链接进来，会从公共仓解析 vue 等运行时；只保留企业仓这一份，避免两份 Vue。
  resolve: {
    dedupe: ["vue", "vue-router", "vue-i18n", "element-plus", "pinia"],
    alias: [{ find: /^apps-sdk:edition$/, replacement: editionSource }],
  },
  build: {
    outDir: fileURLToPath(new URL("../../../dist/web", import.meta.url)),
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    host: "0.0.0.0",
    strictPort: true,
    hmr: { clientPort: 8080, path: "__hmr/workbench" },
    // 共享网页源码在相邻公共仓，位于企业 workspace 根之外。
    fs: {
      allow: [
        searchForWorkspaceRoot(webRoot),
        fileURLToPath(new URL("../../../../ontomato", import.meta.url)),
      ],
    },
  },
  };
});
