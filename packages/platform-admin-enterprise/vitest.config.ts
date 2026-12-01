import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [vue()],
  test: {
    environment: "happy-dom",
    include: ["src/**/__tests__/**/*.test.ts"],
    // 页面组件测试在 CI 共享执行器上比本机慢约 6 倍，首个用例还要承担组件库加载；默认 5 秒会误报超时。
    testTimeout: 20000,
  },
});
