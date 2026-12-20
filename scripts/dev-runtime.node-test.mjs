import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, relative } from "node:path";
import { test } from "node:test";
import { runtimeEnvironment } from "./dev-runtime.mjs";
import { configuration } from "./dev-command.mjs";
import { classify, runtimePort } from "./dev-stack.mjs";

test("dev shares a persistent credential and keeps data in the calling checkout", t => {
  const root = mkdtempSync(join(tmpdir(), "runtime-dev-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  writeFileSync(join(root, ".env"), "POSTGRES_USER=fixture\nPOSTGRES_PASSWORD=private\nDATA_QUERY_BASE_URL=http://127.0.0.1:18087\nAGENT_RUNTIME_PORT=3131\n");
  const product = { root, runtimeDatabase: "fixture_database" };
  const modelInferenceToken = "fixture-model-inference-token";
  const first = runtimeEnvironment(product, {
    AGENT_RUNTIME_MODEL_INFERENCE_TOKEN: modelInferenceToken,
  });
  const second = runtimeEnvironment(product, {});
  assert.equal(first.AGENT_RUNTIME_MODEL_INFERENCE_TOKEN, modelInferenceToken);
  assert.equal(first.AGENT_RUNTIME_SERVICE_TOKEN, second.AGENT_RUNTIME_SERVICE_TOKEN);
  assert.ok(first.ONTOMATO_MODEL_RUNTIME_TOKEN);
  assert.equal(first.ONTOMATO_MODEL_RUNTIME_TOKEN, second.ONTOMATO_MODEL_RUNTIME_TOKEN);
  assert.ok(first.SA_TOKEN_JWT_SECRET);
  assert.equal(first.SA_TOKEN_JWT_SECRET, second.SA_TOKEN_JWT_SECRET);
  assert.ok(first.ONTOMATO_AUTH_SALT);
  assert.equal(first.ONTOMATO_AUTH_SALT, second.ONTOMATO_AUTH_SALT);
  assert.ok(first.ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD);
  assert.equal(first.ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD, second.ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD);
  assert.equal(statSync(join(root, ".secrets/auth.env")).mode & 0o777, 0o600);
  assert.equal(configuration("server", product, first).env.ONTOMATO_MODEL_RUNTIME_TOKEN,
    second.ONTOMATO_MODEL_RUNTIME_TOKEN);
  const hosts = JSON.parse(first.AGENT_RUNTIME_HOSTS);
  assert.equal(hosts[0].token, first.AGENT_RUNTIME_SERVICE_TOKEN);
  assert.deepEqual(hosts.map(host => ({
    id: host.id,
    providers: host.providers,
    publishProviders: host.publishProviders,
    enginePlugins: host.enginePlugins,
  })), [
    { id: "workbench", providers: ["platform"], publishProviders: ["platform"], enginePlugins: true },
    { id: "ontology", providers: ["platform"], publishProviders: ["platform"], enginePlugins: undefined },
  ]);
  assert.equal(first.AGENT_RUNTIME_DATABASE, "fixture_database");
  assert.equal(runtimeEnvironment(product, { POSTGRES_DB: "custom_platform" }).AGENT_RUNTIME_DATABASE, "custom_platform");
  assert.equal(
    runtimeEnvironment(product, { POSTGRES_DB: "custom_platform", AGENT_RUNTIME_DATABASE: "explicit_runtime" }).AGENT_RUNTIME_DATABASE,
    "explicit_runtime",
  );
  assert.equal(first.AGENT_RUNTIME_URL, "http://127.0.0.1:3131");
  assert.equal(new URL(first.AGENT_RUNTIME_CALLBACK_URL).origin, "http://host.docker.internal:3000");
  assert.equal(new URL(JSON.parse(first.AGENT_CHANNEL_PROVIDERS).find(provider => provider.id === "ontology").url).origin,
    "http://127.0.0.1:18087");
  assert.equal(relative(root, first.AGENT_RUNTIME_ROOT).startsWith(".."), false);
  assert.equal(statSync(join(root, ".secrets/agent-runtime.env")).mode & 0o777, 0o600);
  assert.doesNotMatch(readFileSync(join(root, ".env"), "utf8"), /AGENT_RUNTIME_SERVICE_TOKEN/);
  // Still identify native processes left by older development entries.
  const command = `node /public/node_modules/tsx/dist/cli.mjs watch /public/apps/agent-runtime/src/index.ts --dev-root ${root}`;
  const ctx = { root, javaEnvFile: join(root, ".env") };
  assert.equal(classify(command, root, ctx), "frontend-root");
  assert.equal(classify(command, root + "-other", ctx), undefined);
  assert.equal(classify(command.replace("node ", "node -e "), root, ctx), undefined);
  assert.equal(runtimePort(ctx, {}), 3131);
  assert.equal(runtimePort(ctx, { AGENT_RUNTIME_PORT: "3232" }), 3232);
});
