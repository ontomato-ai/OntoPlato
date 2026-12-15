import { fileURLToPath } from "node:url";
import type { ConformanceAdapter } from "../../__tests__/conformance/adapter";
import { createDshPlugin } from "./index";

const launcher = fileURLToPath(new URL("./launch.mjs", import.meta.url));

export default {
  name: "DSH",
  create: () => createDshPlugin(process.env.ONTO_TEST_DSH ?? launcher),
  launch: (_command, args) => [process.execPath, ...args],
  protocol: "chat",
  nativeInstructions: /You are an AI agent powered by DeepSeek Harness/,
  nativeCommand: command => ({ name: "bash", args: { command, description: "Run the fixture command" } }),
  limitations: {
    steering: "The DSH SDK only exposes ordinary session/prompt input (CAPABILITIES.md).",
    interruption: "The DSH SDK has no interrupt method (CAPABILITIES.md).",
    historyImport: "The DSH SDK can only resume its own persisted history (CAPABILITIES.md).",
  },
} satisfies ConformanceAdapter;
