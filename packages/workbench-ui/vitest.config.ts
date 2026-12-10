import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";
import { elementComponents } from "../apps-sdk/element-components.mjs";
import { vitestTimeouts } from "../../scripts/vitest-defaults";

export default defineConfig({
  plugins: [vue(), elementComponents()],
  test: {
    ...vitestTimeouts(["src/__tests__/setup.ts"]),
    environment: "happy-dom",
    include: ["src/**/__tests__/**/*.test.ts"],
  },
});
