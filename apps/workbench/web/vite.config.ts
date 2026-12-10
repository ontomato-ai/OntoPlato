import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, searchForWorkspaceRoot } from "vite";
import { entryRecoveryPlugin } from "@ontomato/platform-web/entry-recovery";
import { workbenchBrowserPlugins } from "../node_modules/@ontomato/apps-sdk/workbench-web-plugins.mjs";

const webRoot = fileURLToPath(new URL(".", import.meta.url));

// Web assets are emitted to repository root dist/web for the production Node server.
export default defineConfig(({ command, mode }) => {
  const env = { ...loadEnv(mode, fileURLToPath(new URL("../../../", import.meta.url)), ""), ...process.env };
  const prefix = env.PUBLIC_BASE_PATH || "";
  return {
    base: command === "serve" ? `${prefix}/` : "./",
    plugins: workbenchBrowserPlugins({ entryRecovery: entryRecoveryPlugin }),
    root: webRoot,
    // Keep a single Vue/UI runtime copy across workspace packages.
    resolve: {
      dedupe: ["vue", "vue-router", "vue-i18n", "element-plus", "pinia"],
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
      fs: {
        allow: [searchForWorkspaceRoot(webRoot)],
      },
    },
  };
});
