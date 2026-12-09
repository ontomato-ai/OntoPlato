import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";
import { vitestTimeouts } from "../../scripts/vitest-defaults";

export default defineConfig({
  plugins: [vue()],
  test: {
    ...vitestTimeouts(),
    environment: "happy-dom",
    // Inject the menu components' real scoped styles so layout rules can be asserted through computed styles.
    css: { include: [/\/(AppMenu|AppPanelPages)\.vue/] },
    include: ["src/**/__tests__/**/*.test.ts"],
  },
});
