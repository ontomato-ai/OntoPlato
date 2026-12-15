import { join } from "node:path";

export function profile({ state, workspace, prompt, engineTools }) {
  return [
    ["@deepseek-ai/cordis-plugin-timer"],
    ["@deepseek-ai/dsh-llm"],
    ["@deepseek-ai/dsh-session-store"],
    ["@deepseek-ai/dsh-session-persistence-jsonl", { root: join(state, "sessions"), compression: "none" }],
    ["@deepseek-ai/dsh-session-data-persisted"],
    ["@deepseek-ai/dsh-session-projection"],
    ["@deepseek-ai/dsh-sandbox-local"],
    ["@deepseek-ai/dsh-fs-local"],
    ["@deepseek-ai/dsh-attachment-local", { dshHome: state }],
    ["@deepseek-ai/dsh-working-directory"],
    ["@deepseek-ai/dsh-token-meter"],
    ["@deepseek-ai/dsh-compaction-basic"],
    ["@deepseek-ai/dsh-sandbox-policy", { mode: "danger-full-access", workspaceRoot: workspace }],
    ["@deepseek-ai/dsh-subprocess-local"],
    // The pinned sdk-minimal system-prompt row, with the platform suffix added.
    ["@deepseek-ai/dsh-system-prompt", {
      includeHarnessIdentity: false,
      includeRuntimeContext: false,
      personaPrefix: "You are a helpful software engineer assistant.",
      personaSuffix: prompt.system,
    }],
    ["@deepseek-ai/dsh-working-directory-context"],
    ["@deepseek-ai/dsh-tools"],
    ["@deepseek-ai/dsh-tool-registry-native"],
    ["@deepseek-ai/dsh-agent"],
    ["@deepseek-ai/dsh-agent-loop"],
    ["@deepseek-ai/dsh-compaction-image-offload"],
    ["@deepseek-ai/dsh-session-title", { fallbackMaxWords: 5, fallbackMaxBytes: 40, maxTitleBytes: 80 }],
    ["@deepseek-ai/dsh-session-checkpoint-policy"],
    ["@deepseek-ai/dsh-user-approval", { policy: "never" }],
    ...(engineTools ? [
      ["@deepseek-ai/dsh-tool-fs", { read: true, readImage: false, write: true, edit: true, applyPatch: false }],
      ["@deepseek-ai/dsh-shell-env"],
      ["@deepseek-ai/dsh-bash-sandbox"],
      ["@deepseek-ai/dsh-tool-bash", { enableRunInBackground: false }],
    ] : []),
  ];
}
