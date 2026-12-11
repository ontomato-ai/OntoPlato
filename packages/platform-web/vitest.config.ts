import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";
import { elementComponents } from "../apps-sdk/element-components.mjs";
import { vitestTimeouts } from "../../scripts/vitest-defaults";

export default defineConfig({
  plugins: [vue(), elementComponents()],
  test: {
    ...vitestTimeouts(),
    environment: "happy-dom",
    setupFiles: ["./src/__tests__/setup.ts"],
    include: ["src/**/__tests__/**/*.test.ts"],
    // Time-zone assertions need the real process zone; forked workers honor a TZ change inside the test.
    poolMatchGlobs: [["**/list-summary-overlay-parity.test.ts", "forks"]] as [string, "forks"][],
  },
});
