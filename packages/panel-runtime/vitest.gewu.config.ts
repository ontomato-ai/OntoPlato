import { mergeConfig } from "vitest/config";
import base from "./vitest.config";

export default mergeConfig(base, {
  test: {
    include: [
      "src/core/__tests__/gewu-business-questions-r4.test.ts",
      "src/core/__tests__/gewu-workbench-fusion-panels-r6.test.ts",
    ],
  },
});
