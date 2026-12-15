import { fileURLToPath } from "node:url";
import type { ConformanceAdapter } from "../../__tests__/conformance/adapter";
import { createOpenCodePlugin } from "./index";

export default {
  name: "OpenCode",
  create: () =>
    process.env.ONTO_TEST_OPENCODE
      ? createOpenCodePlugin(
          process.env.ONTO_TEST_OPENCODE,
          fileURLToPath(new URL("./launch.mjs", import.meta.url)),
          fileURLToPath(new URL("./bridge-plugin", import.meta.url)),
        )
      : undefined,
  launch: (_command, args) => [process.execPath, ...args],
  protocol: "chat",
  nativeInstructions: /You are an AI agent running in OpenCode/,
  nativeCommand: (command) => ({ name: "shell", args: { command } }),
  nativeTools: ["read", "write", "edit", "glob", "grep", "shell"],
  lengthContinuation: {
    exhausted: {
      continuations: 2,
      errorMessage: /Response still truncated after two output token limit continuations/,
    },
  },
  limitations: {
    historyImport: "OpenCode v2.5.1 has no stable public external-history import API (CAPABILITIES.md).",
  },
} satisfies ConformanceAdapter;
