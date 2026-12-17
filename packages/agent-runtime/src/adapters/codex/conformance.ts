import { fileURLToPath } from "node:url";
import type { ConformanceAdapter } from "../../__tests__/conformance/adapter";
import { createCodexPlugin } from "./index";

export default {
  name: "Codex",
  create: () => process.env.ONTO_TEST_CODEX
    ? createCodexPlugin(process.env.ONTO_TEST_CODEX, fileURLToPath(new URL("./launch.mjs", import.meta.url)))
    : undefined,
  launch: (_command, args) => [process.execPath, ...args],
  protocol: "responses",
  nativeInstructions: /You are Codex/,
  nativeCommand: command => ({ name: "exec_command", args: { cmd: command } }),
  limitations: {
    modelCallBoundary: "App-server reports items, without a model call ID or boundaries (CAPABILITIES.md).",
    lengthStop: "The app-server terminal notification has no reliable length stop (CAPABILITIES.md).",
  },
} satisfies ConformanceAdapter;
