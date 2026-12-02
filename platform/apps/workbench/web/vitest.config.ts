import { availableParallelism } from "node:os";
import { fileURLToPath, pathToFileURL } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";
import { elementComponents } from "../node_modules/@ontomato/apps-sdk/element-components.mjs";
import { panelAppearance } from "../node_modules/@ontomato/apps-sdk/panel-appearance.mjs";
import { vitestTimeouts } from "../../../../ontomato/scripts/vitest-defaults";

/*
 * Core packages are linked from ../ontomato and would otherwise resolve their own copy of Vue/Element Plus;
 * deduplicate them onto the platform workspace copy so every component shares one runtime.
 *
 * Platform pages run panels directly on the SDK sources, which require build-time plugins and the product edition.
 */
const editionSource = fileURLToPath(new URL("./src/sdk-edition.ts", import.meta.url));
const panelEntry = fileURLToPath(new URL("../../../../ontomato/packages/apps-sdk/src/entries/panel.ts", import.meta.url));

const rawMaxWorkers = process.env.VITEST_MAX_WORKERS?.trim();
const parsedMaxWorkers = rawMaxWorkers && /^[1-9]\d*$/.test(rawMaxWorkers) ? Number(rawMaxWorkers) : Number.NaN;
const maxWorkers = Number.isSafeInteger(parsedMaxWorkers)
  ? parsedMaxWorkers
  : Math.min(4, Math.max(1, availableParallelism()));

/**
 * Full-chain panel tests run workbench-server modules inside the test process, where `import.meta.url` is not a file
 * URL; rewrite it to the on-disk file URL so resource lookups match production.
 */
const serverFileUrls = {
  name: "server-file-urls",
  enforce: "pre" as const,
  transform(code: string, id: string) {
    if (!/\/packages\/(workbench-server|agent-runtime)\/src\//.test(id) || !code.includes("import.meta.url")) return null;
    return code.replaceAll("import.meta.url", JSON.stringify(pathToFileURL(id.split("?")[0]!).href));
  },
};

export default defineConfig(async () => ({
  plugins: [vue(), elementComponents(), await panelAppearance(editionSource), serverFileUrls],
  resolve: {
    dedupe: ["vue", "vue-router", "vue-i18n", "element-plus", "pinia"],
    alias: [
      { find: /^apps-sdk:edition$/, replacement: editionSource },
      { find: /^@ontomato\/sdk\/panel$/, replacement: panelEntry },
    ],
  },
  server: {
    fs: {
      // Allow reading shared packages and Vitest setup under the monorepo root (../ontomato).
      allow: [fileURLToPath(new URL("../../../..", import.meta.url))],
    },
  },
  test: {
    ...vitestTimeouts(["./vitest.setup.ts"]),
    environment: "happy-dom",
    minWorkers: 1,
    maxWorkers,
    include: ["src/**/__tests__/**/*.test.ts"],
  },
}));
