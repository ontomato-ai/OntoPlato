// This repository is public: its workflows must not name internal hosts or internal
// credentials, and a self-hosted runner must never pick up a pull request (anyone can
// open one and run code on it).
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  CONTRACTS_PACKAGE,
  DEDICATED_TEST_PACKAGES,
  SCRIPT_TEST_ONLY_PACKAGES,
  WEB_TEST_PACKAGE,
  catchAllPackageExclusions,
  ciNodeTestMatrix,
} from "./ci-node-tests.mjs";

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

function listWorkspacePackages() {
  const pkgs = [];
  for (const parent of ["packages", "apps"]) {
    const dir = join(root, parent);
    if (!existsSync(dir)) continue;
    for (const name of readdirSync(dir)) {
      const pkgPath = join(dir, name, "package.json");
      if (existsSync(pkgPath)) {
        pkgs.push(JSON.parse(readFileSync(pkgPath, "utf8")));
      }
    }
  }
  return pkgs;
}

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

test("images workflow installs workspace and native GeWu component dependencies before building the final images", () => {
  const workflow = readFileSync(join(github, "workflows", "images.yml"), "utf8");
  const buildJob = parseWorkflowJobs(workflow).get("build") ?? "";
  const buildIndex = buildJob.indexOf('bash scripts/registry.sh build "$ARCH"');
  assert.ok(buildIndex !== -1, "images workflow must build the final images");
  const commands = [
    "npm install --global pnpm@9.15.9",
    "pnpm install --frozen-lockfile",
    "npm ci --prefix services/sync-engine/frontend --no-audit --no-fund",
    "npm ci --prefix applications/data-governance/ui --no-audit --no-fund",
  ];
  let previous = -1;
  for (const command of commands) {
    const installIndex = buildJob.indexOf(command);
    assert.ok(installIndex !== -1, `images workflow must run: ${command}`);
    assert.ok(installIndex < buildIndex, `images workflow must run before building images: ${command}`);
    assert.ok(installIndex > previous, `images workflow dependency steps must keep their order: ${command}`);
    previous = installIndex;
  }
});

test("images workflow builds amd64-only for develop without waiting on checks and promotes guarded releases without rebuilding", () => {
  const workflow = readFileSync(join(github, "workflows", "images.yml"), "utf8");
  const jobs = parseWorkflowJobs(workflow);

  assert.ok(!jobs.has("checks"), "images.yml must not run checks; post-merge checks belong in pr-checks.yml");
  const buildJob = jobs.get("build") ?? "";
  assert.match(buildJob, /^\s*needs:\s*\[tag-guard\]/m);
  const matrixMatch = buildJob.match(
    /^\s*matrix:\s*\$\{\{\s*fromJson\(\(github\.ref == 'refs\/heads\/develop' \|\| github\.ref == 'refs\/heads\/feat\/taxis'\) && '([^']+)' \|\| '([^']+)'\)\s*\}\}\s*$/m,
  );
  assert.ok(matrixMatch, "build job matrix must select amd64 for develop and feat/taxis via fromJson");
  assert.deepEqual(JSON.parse(matrixMatch[1]), {
    include: [{ arch: "amd64", runner: "ubuntu-24.04" }],
  });
  assert.deepEqual(JSON.parse(matrixMatch[2]), {
    include: [
      { arch: "amd64", runner: "ubuntu-24.04" },
      { arch: "arm64", runner: "ubuntu-24.04-arm" },
    ],
  });
  const timeoutMatch = buildJob.match(/^\s*timeout-minutes:\s*(\d+)\s*$/m);
  assert.ok(timeoutMatch && Number(timeoutMatch[1]) <= 60, "build job timeout-minutes must stay bounded (<= 60)");

  const indexJob = jobs.get("index") ?? "";
  assert.match(indexJob, /^\s*needs:\s*\[tag-guard,\s*build\]/m);
  assert.doesNotMatch(indexJob, /\bchecks\b/, "index must not wait on checks");
  assert.match(buildJob, /needs\.tag-guard\.result == 'success' && needs\.tag-guard\.outputs\.kind == 'rc'/);
  assert.match(indexJob, /needs\.tag-guard\.result == 'success' && needs\.tag-guard\.outputs\.kind == 'release'/);
  assert.match(indexJob, /needs\.build\.result == 'success'/);
});

test("pr-checks workflow covers required branches and exposes the aggregate checks gate", () => {
  const workflow = readFileSync(join(github, "workflows", "pr-checks.yml"), "utf8");
  assert.match(workflow, /pull_request:\s*\n\s*branches:\s*\["develop",\s*"release\/\*",\s*"main",\s*"feat\/taxis"\]/);
  assert.match(workflow, /push:\s*\n\s*branches:\s*\["develop"\]/);

  const jobs = parseWorkflowJobs(workflow);
  const checksGate = jobs.get("checks");
  assert.ok(checksGate, "pr-checks.yml must keep the aggregate 'checks' gate required by branch protection");
  assert.match(checksGate, /^\s*if:\s*always\(\)/m);
  assert.match(checksGate, /^\s*needs:\s*\[[^\]]+\]/m);
});

test("CI node test shards cover every workspace test package without silent gaps", () => {
  const workspacePkgs = listWorkspacePackages();
  const matrix = ciNodeTestMatrix();
  const phases = new Set(matrix.map((entry) => entry.phase));

  // Union of packages covered by CI shards:
  // 1. packages phase: contracts + all workspace packages not in catchAllPackageExclusions(true)
  // 2. dedicated package phases: DEDICATED_TEST_PACKAGES
  // 3. web phase: WEB_TEST_PACKAGE (test:web)
  // 4. script-tests: SCRIPT_TEST_ONLY_PACKAGES
  const excludedFromCatchAll = new Set(catchAllPackageExclusions(true));
  const coveredTestPkgs = new Set([
    ...(phases.has("packages") ? [CONTRACTS_PACKAGE] : []),
    ...SCRIPT_TEST_ONLY_PACKAGES,
  ]);
  for (const pkg of DEDICATED_TEST_PACKAGES) {
    assert.ok(phases.has(pkg), `Dedicated test package '${pkg}' missing from ciNodeTestMatrix()`);
    coveredTestPkgs.add(pkg);
  }
  for (const pkg of workspacePkgs) {
    if (pkg.scripts?.test && !excludedFromCatchAll.has(pkg.name) && phases.has("packages")) {
      coveredTestPkgs.add(pkg.name);
    }
  }

  for (const pkg of workspacePkgs) {
    if (pkg.scripts?.test) {
      assert.ok(coveredTestPkgs.has(pkg.name), `Workspace package '${pkg.name}' has a test script not covered by CI shards`);
    }
    if (pkg.scripts?.["test:web"]) {
      assert.equal(pkg.name, WEB_TEST_PACKAGE, `Unexpected package '${pkg.name}' declaring test:web`);
      assert.ok(phases.has("web"), "Web test shard missing from ciNodeTestMatrix()");
    }
  }
});
