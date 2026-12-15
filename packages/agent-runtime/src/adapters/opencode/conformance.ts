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
    steering:
      "OpenCode v2.5.1 has no reliable non-blocking per-input accept/refuse steering API (/api/session/active includes terminal settlement windows and DELETE inbox returns 204 even for already-delivered items); the runtime delivers late inputs on the next turn (CAPABILITIES.md).",
    historyImport: "OpenCode v2.5.1 has no stable public external-history import API (CAPABILITIES.md).",
  },
} satisfies ConformanceAdapter;
