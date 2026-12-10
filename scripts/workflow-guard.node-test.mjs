// This repository is public: its workflows must not name internal hosts or internal
// credentials, and a self-hosted runner must never pick up a pull request (anyone can
// open one and run code on it).
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const github = join(root, ".github");

function files(directory) {
  return readdirSync(directory).flatMap((name) => {
    const path = join(directory, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

const INTERNAL = [
  /\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b/,
  /\b192\.168\.\d{1,3}\.\d{1,3}\b/,
  /uino\.(com|cn)/i,
  /\bHARBOR_[A-Z_]+/,
  /\bGITLAB_[A-Z_]+/,
  /\bNAS_[A-Z_]+/,
];

test("workflow files name no internal hosts or credentials", () => {
  for (const file of files(github)) {
    const text = readFileSync(file, "utf8");
    for (const pattern of INTERNAL) {
      assert.doesNotMatch(text, pattern, `${relative(root, file)} matches ${pattern}`);
    }
  }
});

test("no workflow triggered by pull requests uses a self-hosted runner", () => {
  for (const file of files(join(github, "workflows"))) {
    const text = readFileSync(file, "utf8");
    if (/^\s*pull_request(_target)?\s*:/m.test(text) || /\bpull_request(_target)?\b/.test(text.split(/^jobs:/m)[0])) {
      assert.doesNotMatch(text, /self-hosted/, `${relative(root, file)} runs pull requests on a self-hosted runner`);
    }
  }
});

test("images workflow keeps BuildKit cache in a dedicated package and read-only on rehearsal refs", () => {
  const workflow = readFileSync(join(github, "workflows", "images.yml"), "utf8");
  const registry = readFileSync(join(root, "scripts", "registry.sh"), "utf8");
  const loginIndex = workflow.indexOf("docker login ghcr.io");
  const buildIndex = workflow.indexOf('bash scripts/registry.sh build "$ARCH"');
  assert.ok(loginIndex !== -1 && buildIndex !== -1 && loginIndex < buildIndex, "docker login must run before image builds so BuildKit can use GHCR cache");
  assert.match(workflow, /BUILD_CACHE_REPO:\s*\$\{\{\s*env\.REGISTRY\s*\}\}\/ontoplato-build-cache/);
  assert.match(workflow, /BUILD_CACHE_READ_ONLY:\s*\$\{\{\s*github\.ref != 'refs\/heads\/develop' && github\.ref != 'refs\/heads\/main' && github\.ref_type != 'tag'\s*\}\}/);
  assert.match(registry, /BUILD_CACHE_REF="\$\{BUILD_CACHE_REPO\}:\$\{target\}-\$\{arch\}"/);
});

test("pr-checks workflow covers develop, release/*, and main pull requests", () => {
  const workflow = readFileSync(join(github, "workflows", "pr-checks.yml"), "utf8");
  assert.match(workflow, /branches:\s*\["develop",\s*"release\/\*",\s*"main"\]/);
});
