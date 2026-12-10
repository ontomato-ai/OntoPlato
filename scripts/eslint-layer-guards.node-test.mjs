import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const eslint = new ESLint({
  cwd: repoRoot,
  overrideConfigFile: path.join(repoRoot, "eslint.config.js"),
});

async function restrictedMessages(relFile, code) {
  const [result] = await eslint.lintText(code, { filePath: path.join(repoRoot, relFile) });
  return result.messages
    .filter((m) => m.ruleId === "no-restricted-imports" || m.ruleId === "@typescript-eslint/no-restricted-imports")
    .map((m) => m.message);
}

async function assertForbidden(relFile, specifiers) {
  for (const spec of specifiers) {
    const msgs = await restrictedMessages(relFile, `import "${spec}";\n`);
    assert.ok(msgs.length > 0, `Expected ${relFile} to reject import "${spec}"`);
  }
}

async function assertAllowed(relFile, specifiers) {
  for (const spec of specifiers) {
    const msgs = await restrictedMessages(relFile, `import "${spec}";\n`);
    assert.deepEqual(msgs, [], `Expected ${relFile} to allow import "${spec}", got: ${msgs.join("; ")}`);
  }
}

test("Layer 0 guards block cross-layer and retired imports", async () => {
  await assertForbidden("packages/contracts/src/sample.ts", [
    "@ontomato/apps-sdk",
    "@ontomato/workbench-server",
    "@ontomato/ontology-manager",
    "../../apps-sdk/src/panel/direct",
  ]);
  await assertAllowed("packages/contracts/src/read-owners/sample.ts", ["../apps-sdk"]);

  await assertForbidden("packages/contracts/scripts/sample.mjs", [
    "@ontomato/apps-sdk",
    "../../apps-sdk/src/panel/direct.ts",
    "../../workbench-server/src/index.ts",
  ]);
  await assertAllowed("packages/contracts/scripts/sample.mjs", ["../src/apps-sdk.ts"]);

  await assertForbidden("packages/design-tokens/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/foundation-ui",
    "../../contracts/src/index",
  ]);

  await assertForbidden("packages/markdown/src/sample.ts", [
    "vue",
    "@ontomato/contracts",
    "../../contracts/src/index",
  ]);
  await assertAllowed("packages/markdown/src/sample.ts", ["stream-markdown-parser"]);

  await assertForbidden("packages/model-directory/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/agent-runtime",
  ]);

  await assertForbidden("packages/service-logging/src/sample.ts", [
    "@ontomato/workbench-server",
    "@ontomato/platform-core",
  ]);
  await assertAllowed("packages/service-logging/src/sample.ts", ["@ontomato/contracts"]);
});

test("Layer 1A and 1B guards enforce strict downward boundaries", async () => {
  await assertForbidden("packages/platform-auth/src/sample.ts", [
    "@ontomato/platform-core",
    "@ontomato/foundation-ui",
    "@ontomato/workbench-ui",
  ]);
  await assertAllowed("packages/platform-auth/src/sample.ts", ["@ontomato/contracts"]);

  await assertForbidden("packages/platform-core/src/sample.ts", [
    "@ontomato/panel-runtime",
    "@ontomato/apps-sdk",
    "@ontomato/platform-shell",
    "@ontomato/platform-web",
    "@ontomato/workbench-server",
    "@ontomato/ontology-manager",
    "../../apps-sdk/src/index",
  ]);
  await assertAllowed("packages/platform-core/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/platform-auth",
    "@ontomato/agent-shell-ui",
  ]);

  await assertForbidden("packages/foundation-ui/src/sample.ts", [
    "@ontomato/platform-core",
    "@ontomato/platform-shell",
    "@ontomato/apps-sdk",
    "../../platform-shell/src/index",
  ]);
  await assertAllowed("packages/foundation-ui/src/sample.ts", [
    "vue",
    "@ontomato/design-tokens",
    "@ontomato/markdown",
    "@ontomato/contracts/application-icons",
  ]);

  await assertForbidden("packages/agent-shell-ui/src/sample.ts", [
    "@ontomato/platform-core",
    "@ontomato/panel-runtime",
    "@ontomato/apps-sdk",
    "../../../apps-sdk/src/chat/session-read",
    "pinia",
    "element-plus",
  ]);
  await assertAllowed("packages/agent-shell-ui/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/foundation-ui",
  ]);
});

test("Layer 2A and 2B guards prevent upward and server penetration", async () => {
  await assertForbidden("packages/panel-runtime/src/sample.ts", [
    "@ontomato/apps-sdk",
    "@ontomato/platform-shell",
    "@ontomato/platform-web",
    "@ontomato/builtin-panels",
    "@ontomato/platform-admin",
    "@ontomato/workbench-server",
    "@ontomato/workbench-ui",
  ]);
  await assertAllowed("packages/panel-runtime/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/platform-core",
    "@ontomato/foundation-ui",
    "@ontomato/agent-shell-ui",
  ]);

  await assertForbidden("packages/apps-sdk/src/sample.ts", [
    "@ontomato/platform-shell",
    "@ontomato/platform-web",
    "@ontomato/platform-admin",
    "@ontomato/builtin-panels",
    "@ontomato/workbench-server",
    "@ontomato/ontology-manager",
    "@ontomato/platform-schedules",
    "@ontomato/workbench-ui",
  ]);
  await assertAllowed("packages/apps-sdk/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/platform-core",
    "@ontomato/foundation-ui",
    "@ontomato/agent-shell-ui",
    "@ontomato/panel-runtime",
  ]);

  await assertForbidden("packages/apps-sdk/build.mjs", [
    "../workbench-server/src/services/product-panels/type-table.ts",
    "@ontomato/platform-shell",
  ]);
  await assertAllowed("packages/apps-sdk/build.mjs", ["../contracts/src/execution-context.ts"]);
});

test("Layer 3 and Layer 4 guards prevent cycles, direct panel coupling, and retired packages", async () => {
  await assertForbidden("packages/platform-shell/src/sample.ts", [
    "@ontomato/platform-web",
    "@ontomato/platform-admin",
    "@ontomato/builtin-panels",
    "@ontomato/workbench-server",
    "@ontomato/ontology-manager",
  ]);
  await assertAllowed("packages/platform-shell/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/foundation-ui",
    "@ontomato/panel-runtime",
  ]);

  await assertForbidden("packages/platform-web/src/sample.ts", [
    "@ontomato/builtin-panels",
    "@ontomato/workbench-server",
    "@ontomato/agent-runtime",
    "@ontomato/workbench-ui",
    "../../workbench-server/src/index",
  ]);
  await assertAllowed("packages/platform-web/src/sample.ts", [
    "@ontomato/platform-shell",
    "@ontomato/platform-admin",
    "@ontomato/panel-runtime",
    "@ontomato/apps-sdk",
  ]);

  await assertForbidden("packages/builtin-panels/ontology/sample/panel.mjs", [
    "@ontomato/platform-core",
    "@ontomato/apps-sdk",
    "@ontomato/panel-runtime",
    "../../../apps-sdk/src/index",
  ]);
  await assertAllowed("packages/builtin-panels/ontology/sample/panel.mjs", [
    "vue",
    "@ontomato/sdk/panel",
  ]);

  await assertForbidden("packages/builtin-panels/index.mjs", [
    "@ontomato/contracts",
    "../contracts/src/index",
  ]);
  await assertAllowed("packages/builtin-panels/index.mjs", ["node:path"]);

  await assertForbidden("packages/platform-admin/src/sample.ts", [
    "@ontomato/platform-web",
    "@ontomato/builtin-panels",
    "@ontomato/workbench-server",
    "@ontomato/ontology-manager",
  ]);
  await assertAllowed("packages/platform-admin/src/sample.ts", [
    "@ontomato/platform-shell",
    "@ontomato/platform-auth",
    "@ontomato/foundation-ui",
  ]);

  await assertForbidden("apps/workbench/web/src/sample.ts", [
    "@ontomato/builtin-panels",
    "@ontomato/workbench-server",
    "@ontomato/workbench-ui",
    "../../../../packages/apps-sdk/src/index",
  ]);
  await assertAllowed("apps/workbench/web/src/sample.ts", [
    "@ontomato/platform-web",
    "@ontomato/platform-admin",
    "@ontomato/platform-core",
  ]);
});

test("workbench-server guards block frontend/retired imports while preserving internal server layer rules", async () => {
  await assertForbidden("packages/workbench-server/src/sample.ts", [
    "@ontomato/apps-sdk",
    "@ontomato/panel-runtime",
    "@ontomato/platform-core",
    "@ontomato/foundation-ui",
    "@ontomato/builtin-panels",
    "@ontomato/platform-schedules",
    "../../platform-schedules/src/index",
  ]);
  await assertAllowed("packages/workbench-server/src/sample.ts", [
    "@ontomato/contracts",
    "@ontomato/service-logging",
    "@ontomato/markdown",
  ]);

  // Verify sublayer rules did not overwrite external boundary rules, and vice versa.
  await assertForbidden("packages/workbench-server/src/services/sample.ts", [
    "@ontomato/apps-sdk",
    "../api/routes",
  ]);
  await assertForbidden("packages/workbench-server/src/api/routes/sample.ts", [
    "@ontomato/platform-web",
    "pg",
    "../../infrastructure/postgres",
  ]);
});
