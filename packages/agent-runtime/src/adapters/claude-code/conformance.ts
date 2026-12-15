import { fileURLToPath } from "node:url";
import type { ConformanceAdapter } from "../../__tests__/conformance/adapter";
import { createClaudePlugin } from "./index";

export default {
  name: "Claude Code",
  create: () => process.env.ONTO_TEST_CLAUDE_CODE
    ? createClaudePlugin(process.env.ONTO_TEST_CLAUDE_CODE, fileURLToPath(new URL("./bridge.mjs", import.meta.url)))
    : undefined,
  launch: (_command, args) => [process.execPath, ...args],
  protocol: "chat",
  nativeInstructions: /You are Claude Code/,
  nativeCommand: command => ({ name: "Bash", args: { command } }),
  platformToolName: name => `mcp__platform__${name}`,
  lengthContinuation: {},
  rejectedCallAttempts: 3,
  limitations: {
    steering: "Streaming input queues turns. The adapter leaves mid-tool input to the runtime's next turn.",
    historyImport: "The SDK resumes native transcripts. The runtime hands platform history over as context.",
  },
} satisfies ConformanceAdapter;
