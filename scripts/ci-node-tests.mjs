#!/usr/bin/env node
// Single source of truth for Node unit test sharding across local `pnpm test`,
// Dockerized `scripts/ci-test.sh`, and `.github/workflows/pr-checks.yml`.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

export const PREBUILD_PACKAGE = "@ontomato/skill-scripts";
export const CONTRACTS_PACKAGE = "@ontomato/contracts";
/** Packages whose `test` script runs under `pnpm test:scripts` (node:test) rather than Vitest. */
export const SCRIPT_TEST_ONLY_PACKAGES = ["@ontomato/apps-sdk"];
/** Heavy workspace packages run as dedicated CI shards. */
export const DEDICATED_TEST_PACKAGES = [
  "@ontomato/workbench-server",
  "@ontomato/platform-web",
];
export const WEB_TEST_PACKAGE = "@ontomato/workbench";
export const WEB_TEST_SHARDS = 2;

export function ciNodeTestMatrix() {
  const entries = [
    { name: "packages", phase: "packages" },
    ...DEDICATED_TEST_PACKAGES.map((pkg) => ({
      name: pkg.replace(/^@ontomato\//, ""),
      phase: pkg,
    })),
  ];
  for (let i = 1; i <= WEB_TEST_SHARDS; i += 1) {
    entries.push({
      name: `workbench-web-${i}`,
      phase: "web",
      shard: `${i}/${WEB_TEST_SHARDS}`,
    });
  }
  return entries;
}

/** Exclusions for the catch-all workspace package sweep (so no package is run twice). */
export function catchAllPackageExclusions(includeDedicated = true) {
  return [
    CONTRACTS_PACKAGE,
    ...SCRIPT_TEST_ONLY_PACKAGES,
    ...(includeDedicated ? DEDICATED_TEST_PACKAGES : []),
  ];
}

function runPnpm(args) {
  const result = spawnSync("pnpm", args, { stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}

function workerFlags(workers) {
  return ["--minWorkers=1", `--maxWorkers=${workers}`];
}

export function runNodeTestPhase(phase, { shard = "", workers = 2 } = {}) {
  runPnpm(["--filter", PREBUILD_PACKAGE, "build"]);

  if (phase === "all") {
    runPnpm(["--filter", CONTRACTS_PACKAGE, "test"]);
    runPnpm([
      "--workspace-concurrency=1",
      "-r",
      ...catchAllPackageExclusions(false).flatMap((pkg) => ["--filter", `!${pkg}`]),
      "--if-present",
      "run",
      "test",
      ...workerFlags(workers),
    ]);
    runPnpm(["--filter", WEB_TEST_PACKAGE, "run", "test:web", ...workerFlags(workers)]);
    return;
  }

  if (phase === "packages") {
    runPnpm(["--filter", CONTRACTS_PACKAGE, "test"]);
    runPnpm([
      "--workspace-concurrency=1",
      "-r",
      ...catchAllPackageExclusions(true).flatMap((pkg) => ["--filter", `!${pkg}`]),
      "--if-present",
      "run",
      "test",
      ...workerFlags(workers),
    ]);
    return;
  }

  if (DEDICATED_TEST_PACKAGES.includes(phase)) {
    runPnpm(["--filter", phase, "run", "test", ...workerFlags(workers)]);
    return;
  }

  if (phase === "web") {
    const args = shard ? [`--shard=${shard}`, ...workerFlags(workers)] : workerFlags(workers);
    runPnpm(["--filter", WEB_TEST_PACKAGE, "run", "test:web", ...args]);
    return;
  }

  console.error(`Unknown node test phase: ${phase}`);
  process.exit(2);
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1];
if (isMain) {
  const args = process.argv.slice(2);
  if (args.includes("--github-matrix")) {
    process.stdout.write(`${JSON.stringify({ include: ciNodeTestMatrix() })}\n`);
  } else {
    let workers = 2;
    const positional = [];
    for (const arg of args) {
      if (arg.startsWith("--workers=")) {
        workers = Math.max(1, Number.parseInt(arg.slice("--workers=".length), 10) || 2);
      } else {
        positional.push(arg);
      }
    }
    const [phase = "all", shard = ""] = positional;
    runNodeTestPhase(phase, { shard, workers });
  }
}
