import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { runCli } from "@deepseek-ai/dsh/lib/bin.js";

const { state, model, prompt, tools, engineTools } = JSON.parse(process.env.ONTO_DSH_CONFIG);
delete process.env.ONTO_DSH_CONFIG;

// sdk-minimal is the standalone SDK composition. Keep its prompt assembly and
// session store, and install only the gateway route and permitted tool rows.
const patch = [
  ...["deepseek-llm-api-extensions", "session-log-deepseek", "plugin-package-inventory-deepseek", "deepseek-auth", "llm-deepseek", "mcp-resources",
    "pty", "terminal-bash", "terminal-pwsh", "persistent-bash", "persistent-pwsh",
    "jobs", "llm-retry"].map(id => ({ id, disabled: true })),
  { id: "system-prompt", config: { personaSuffix: prompt.system } },
  { id: "tool-fs", disabled: !engineTools, config: { read: true, readImage: false, write: true, edit: true, applyPatch: false } },
  { insert: [
    { id: "credentials", name: "@deepseek-ai/dsh-credentials-local" },
    { id: "platform-approval", name: "@deepseek-ai/dsh-user-approval", config: { policy: "never" } },
    { id: "platform-model", name: "@deepseek-ai/dsh-llm-pi-ai", config: {
      providers: {
        ontoplato: {
          api: "openai-completions",
          baseURL: model.baseUrl,
          apiKeyEnv: "ONTO_DSH_LEASE",
          models: [{
            id: model.model,
            contextWindow: model.contextWindow,
            maxTokens: model.maxOutputTokens ?? undefined,
            input: ["text", "image"],
          }],
        },
      },
    } },
    ...(engineTools ? [
      { id: "shell-env", name: "@deepseek-ai/dsh-shell-env" },
      { id: "bash-sandbox", name: "@deepseek-ai/dsh-bash-sandbox" },
      { id: "tool-bash", name: "@deepseek-ai/dsh-tool-bash", config: { enableRunInBackground: false } },
    ] : []),
    { id: "ontoplato-bridge", name: fileURLToPath(new URL("./bridge.mjs", import.meta.url)), config: { tools } },
  ] },
];
const path = join(state, "ontoplato.dsh.yml");
await writeFile(path, JSON.stringify(patch));
process.argv = [process.execPath, process.argv[1], "--profile", "sdk-minimal", "--patch", path];
await runCli();
