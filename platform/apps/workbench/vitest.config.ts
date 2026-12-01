import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",
    include: ["src/**/__tests__/**/*.test.ts"],
    env: {
      DATA_QUERY_BASE_URL: "https://datarag.test",
      DATABASE_URL: "postgresql://test:test@127.0.0.1:5432/test",
      ONTOMATO_MODEL_RUNTIME_TOKEN: "synthetic-model-runtime-token",
    },
    setupFiles: ["./src/__tests__/setup.ts"],
  },
});
