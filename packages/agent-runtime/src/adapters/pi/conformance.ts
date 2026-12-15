import { fileURLToPath } from "node:url";
import type { ConformanceAdapter } from "../../__tests__/conformance/adapter";
import { piPlugin } from "./index";

export default {
  name: piPlugin.displayName,
  create: () => piPlugin,
  launch: () => [process.execPath, fileURLToPath(new URL("./import.mjs", import.meta.url))],
  protocol: "chat",
  nativeInstructions: /<tools>[\s\S]*<rules>/,
  nativeCommand: command => ({ name: "bash", args: { command } }),
} satisfies ConformanceAdapter;
