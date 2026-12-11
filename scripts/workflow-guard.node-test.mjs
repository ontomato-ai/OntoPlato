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
  assert.match(workflow, /pull_request:\s*\n\s*branches:\s*\["develop",\s*"release\/\*",\s*"main"\]/);
  assert.match(workflow, /push:\s*\n\s*branches:\s*\["develop"\]/);
});

function parseWorkflowJobs(text) {
  const jobsSection = text.split(/^jobs:\s*$/m)[1] ?? "";
  const jobs = new Map();
  let currentName = null;
  let currentLines = [];
  for (const line of jobsSection.split(/\r?\n/)) {
    const match = line.match(/^ {2}([a-zA-Z0-9_-]+):\s*$/);
    if (match) {
      if (currentName) jobs.set(currentName, currentLines.join("\n"));
      currentName = match[1];
      currentLines = [];
    } else if (currentName) {
      currentLines.push(line);
    }
  }
  if (currentName) jobs.set(currentName, currentLines.join("\n"));
  return jobs;
}

test("images workflow publishes develop without waiting on checks while gating tags on tag-guard and dual-arch builds", () => {
  const workflow = readFileSync(join(github, "workflows", "images.yml"), "utf8");
  const jobs = parseWorkflowJobs(workflow);

  assert.ok(!jobs.has("checks"), "images.yml must not run checks; post-merge checks belong in pr-checks.yml");
  assert.match(
    workflow,
    /concurrency:\s*\n\s*group:[^\n]+\n\s*cancel-in-progress:\s*\$\{\{\s*startsWith\(github\.ref,\s*'refs\/heads\/ci\/'\)\s*\}\}/,
    "images.yml must keep non-interrupting queue concurrency for develop and tags",
  );

  const buildJob = jobs.get("build") ?? "";
  assert.match(buildJob, /^\s*needs:\s*\[tag-guard\]/m);
  assert.match(buildJob, /arch:\s*amd64/);
  assert.match(buildJob, /arch:\s*arm64/);
  assert.match(buildJob, /bash scripts\/registry\.sh build "\$ARCH"/);
  assert.match(buildJob, /bash scripts\/registry\.sh license "\$ARCH"/);
  assert.match(buildJob, /bash scripts\/registry\.sh smoke "\$ARCH"/);
  assert.match(buildJob, /bash scripts\/registry\.sh push "\$ARCH"/);

  const indexJob = jobs.get("index") ?? "";
  assert.match(indexJob, /^\s*needs:\s*\[tag-guard,\s*build\]/m);
  assert.doesNotMatch(indexJob, /\bchecks\b/, "index must not wait on checks");
  assert.match(indexJob, /needs\.build\.result == 'success'/);
  assert.match(indexJob, /github\.ref == 'refs\/heads\/develop'/);
  assert.match(indexJob, /github\.ref_type == 'tag' && needs\.tag-guard\.result == 'success' && needs\.tag-guard\.outputs\.publish == 'true'/);
});

test("pr-checks workflow parallelizes checks into independent jobs behind a checks gate", () => {
  const workflow = readFileSync(join(github, "workflows", "pr-checks.yml"), "utf8");
  const ciTest = readFileSync(join(root, "scripts", "ci-test.sh"), "utf8");
  const jobs = parseWorkflowJobs(workflow);

  const parallelJobs = ["lint", "typecheck", "node-tests", "script-tests", "java-tests"];
  for (const name of parallelJobs) {
    const body = jobs.get(name);
    assert.ok(body, `pr-checks.yml must define parallel job '${name}'`);
    assert.doesNotMatch(body, /^\s*needs:/m, `parallel job '${name}' must not serialize behind another job`);
  }

  const nodeTestsJob = jobs.get("node-tests") ?? "";
  for (const phase of ["node-tests-packages", "node-tests-workbench-server", "node-tests-platform-web", "node-tests-web"]) {
    assert.match(nodeTestsJob, new RegExp(`phase:\\s*${phase}\\b`));
    assert.match(ciTest, new RegExp(`\\b${phase}\\b`));
  }
  assert.match(nodeTestsJob, /shard:\s*1\/2/);
  assert.match(nodeTestsJob, /shard:\s*2\/2/);

  const checksGate = jobs.get("checks") ?? "";
  assert.match(checksGate, /^\s*needs:\s*\[lint,\s*typecheck,\s*node-tests,\s*script-tests,\s*java-tests\]/m);
  assert.match(checksGate, /^\s*if:\s*always\(\)/m);

  // Verify node-tests-packages only excludes packages explicitly covered elsewhere.
  assert.match(ciTest, /--filter "!@ontomato\/contracts"/);
  assert.match(ciTest, /--filter "!@ontomato\/apps-sdk"/);
  assert.match(ciTest, /--filter "!@ontomato\/workbench-server"/);
  assert.match(ciTest, /--filter "!@ontomato\/platform-web"/);
});
