// Guards public deployment templates, build/runtime defaults, and docs against
// reintroducing retired 4.x deployment identifiers or non-English prose in deploy/.
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const SELF = "scripts/legacy-deploy-names.node-test.mjs";
const SKIP_DIRS = new Set([".git", ".build", "node_modules", "target", "dist", ".dev", "data", ".secrets"]);

function walkFiles(relPath) {
  const full = join(ROOT, relPath);
  const stat = statSync(full);
  if (!stat.isDirectory()) return [relPath];
  const out = [];
  for (const entry of readdirSync(full, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name)) continue;
    const child = `${relPath}/${entry.name}`;
    if (entry.isDirectory()) out.push(...walkFiles(child));
    else if (entry.isFile()) out.push(child);
  }
  return out;
}

function linesWithMatches(relPath, pattern) {
  const hits = [];
  const text = readFileSync(join(ROOT, relPath), "utf8");
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    if (pattern.test(lines[i])) hits.push({ file: relPath, line: i + 1, text: lines[i] });
  }
  return hits;
}

// Explicit allowlist for retained historical identifiers and documented upgrade notes.
function isAllowedLegacyLine(file, lineText) {
  // 1. Retained gateway legacy API prefix.
  if (
    (file === "deploy/docker-compose.yml" || file === "dev/postgres.compose.yml") &&
    /^\s*LEGACY_API_PREFIX:\s*data-agent\s*$/.test(lineText)
  ) {
    return true;
  }
  if (file === "docker/gateway/docker-entrypoint.sh" && lineText.includes("ontomato|data-agent")) {
    return true;
  }
  if (file === "scripts/gateway-routing_test.py" && lineText.includes('"data-agent"')) {
    return true;
  }
  if (
    file === "scripts/deploy-runtime_test.py" &&
    (lineText.includes('LEGACY_API_PREFIX"], "data-agent"') ||
      /assertNotIn\("(?:data-agent|datarag|data-agent-network)"/.test(lineText))
  ) {
    return true;
  }

  // 2. Retained internal container library path (/opt/datarag/lib).
  if (/\/opt\/datarag\/lib\b/.test(lineText)) {
    return true;
  }

  // 3. Retained browser localStorage keys.
  if (/\bdata_agent_(?:token|user|apikey|last_domains)\b/.test(lineText)) {
    return true;
  }

  // 4. Retained built-in application directory (applications/data-agent).
  if (
    (file === "README.md" ||
      file === "README.zh-CN.md" ||
      file === "AGENTS.md" ||
      file === "docs/en/deployment/development.md" ||
      file === "docs/zh/deployment/development.md") &&
    lineText.includes("`applications/`") &&
    lineText.includes("`data-agent`")
  ) {
    return true;
  }

  // 5. Retained public Java plugin contract class name (DataRagConfig) in docs/skills.
  if (/\bDataRagConfig\b/.test(lineText) && !/\b(?:data-agent|data_agent|datarag)\b/.test(lineText)) {
    return true;
  }

  // 6. Explicit upgrade notes documenting how to pin older 4.x defaults in .env.
  if (
    (file === "deploy/README.md" ||
      file === "deploy/README.zh-CN.md" ||
      file === "docs/en/deployment/operations.md" ||
      file === "docs/zh/deployment/operations.md") &&
    lineText.includes("COMPOSE_PROJECT_NAME=data-agent-v4") &&
    lineText.includes("DATA_ENGINE_DB=datarag")
  ) {
    return true;
  }

  // 7. Retained union type member in workbench product types for historical compatibility.
  if (file === "packages/workbench-server/src/product/types.ts" && lineText.includes('logDirEnvName: "DATA_AGENT_LOG_DIR" | "ONTOMATO_LOG_DIR"')) {
    return true;
  }

  return false;
}

test("deploy/ stays English-only outside deploy/README.zh-CN.md", () => {
  const cjk = /[\u4e00-\u9fff]/;
  const switcher = "[English](README.md) | [简体中文](README.zh-CN.md)";
  const violations = [];
  for (const file of walkFiles("deploy")) {
    if (file === "deploy/README.zh-CN.md") continue;
    for (const hit of linesWithMatches(file, cjk)) {
      if (file === "deploy/README.md" && hit.text.trim() === switcher) continue;
      violations.push(`${hit.file}:${hit.line}: ${hit.text}`);
    }
  }
  assert.deepEqual(violations, [], `Unexpected CJK text in deploy/:\n${violations.join("\n")}`);
});

test("Compose files do not hardcode container_name", () => {
  const composeFiles = [
    ...walkFiles("deploy").filter((file) => /\.ya?ml$/.test(file)),
    ...walkFiles("dev").filter((file) => /\.ya?ml$/.test(file)),
  ];
  const violations = [];
  for (const file of composeFiles) {
    for (const hit of linesWithMatches(file, /^\s*container_name\s*:/)) {
      violations.push(`${hit.file}:${hit.line}: ${hit.text}`);
    }
  }
  assert.deepEqual(violations, [], `Hardcoded container_name found:\n${violations.join("\n")}`);
});

test("retired 4.x deploy identifiers do not reappear in repository sources", () => {
  const retired = /\b(?:data-agent-v4|data-agent-postgres(?:-v4)?|data-agent-app-v4|datarag-v4|data-agent-network|POSTGRES_CONTAINER_NAME|DATARAG_CONTAINER_NAME|APP_CONTAINER_NAME|DATA_AGENT_LOG_DIR|initdb\.sql)\b/;
  const roots = [
    "deploy",
    "dev",
    "docker",
    "scripts",
    "apps",
    "packages",
    "docs",
    "skills",
    ".env.example",
    "README.md",
    "README.zh-CN.md",
    "AGENTS.md",
    "Makefile",
  ];
  const violations = [];
  for (const root of roots) {
    for (const file of walkFiles(root)) {
      if (file === SELF) continue;
      for (const hit of linesWithMatches(file, retired)) {
        if (isAllowedLegacyLine(file, hit.text)) continue;
        violations.push(`${hit.file}:${hit.line}: ${hit.text}`);
      }
    }
  }
  assert.deepEqual(violations, [], `Retired 4.x deploy identifiers found:\n${violations.join("\n")}`);
});

test("operational deployment files, runtime defaults, and docs do not hardcode legacy service or database names", () => {
  const legacyNames = /\b(?:data-agent|datarag|data_agent)\b/;
  const surfaces = [
    ...walkFiles("deploy"),
    ...walkFiles("dev"),
    ...walkFiles("docker"),
    ...walkFiles("scripts"),
    ...walkFiles("docs"),
    ...walkFiles("skills"),
    ".env.example",
    "README.md",
    "README.zh-CN.md",
    "AGENTS.md",
    "Makefile",
    "apps/praxis/.env.example",
    "apps/praxis/launch.mjs",
    "apps/praxis/README.md",
    "apps/praxis/docs/ontomato-integration.md",
    "apps/workbench/build.mjs",
    "apps/workbench/build.node-test.mjs",
    "apps/workbench/src/runtime-defaults.ts",
    "apps/data-engine/build.mjs",
    "apps/data-engine/build.node-test.mjs",
    "packages/data-engine-core/conf-defaults/application.yml",
    "packages/data-engine-core/src/main/resources/datarag-core.properties",
    "packages/data-engine-core/src/main/java/io/ontomato/dataengine/core/db/jdbc/JdbcProps.java",
    "packages/data-engine-core/src/main/java/io/ontomato/dataengine/schedules/TriggerUpgrade.java",
    "packages/data-engine-enterprise/src/main/java/io/ontomato/dataengine/schedules/LegacyTriggerStaging.java",
  ];
  const violations = [];
  for (const file of surfaces) {
    if (file === SELF) continue;
    const rel = relative(ROOT, join(ROOT, file));
    for (const hit of linesWithMatches(rel, legacyNames)) {
      if (isAllowedLegacyLine(rel, hit.text)) continue;
      violations.push(`${hit.file}:${hit.line}: ${hit.text}`);
    }
  }
  assert.deepEqual(violations, [], `Hardcoded legacy service/database names found:\n${violations.join("\n")}`);
});
