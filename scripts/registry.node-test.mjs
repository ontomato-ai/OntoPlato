import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const REGISTRY_SCRIPT = join(ROOT, "scripts", "registry.sh");

function runIndex({ refType, refName, builds = ["ontoplato-workbench=5.0.0-ci100.1-gabcdef123456"] }) {
  const work = mkdtempSync(join(tmpdir(), "ontoplato-registry-test-"));
  try {
    const binDir = join(work, "bin");
    const logFile = join(work, "docker.log");
    const buildsFile = join(work, "builds");
    writeFileSync(buildsFile, `${builds.join("\n")}\n`);
    mkdirSync(binDir, { recursive: true });
    const fakeDocker = join(binDir, "docker");
    writeFileSync(
      fakeDocker,
      `#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "${logFile}"
`,
    );
    chmodSync(fakeDocker, 0o755);

    const res = spawnSync("bash", [REGISTRY_SCRIPT, "index", buildsFile], {
      cwd: ROOT,
      encoding: "utf8",
      env: {
        ...process.env,
        PATH: `${binDir}:${process.env.PATH ?? ""}`,
        REGISTRY: "ghcr.io/ontomato-ai",
        GITHUB_REF_TYPE: refType,
        GITHUB_REF_NAME: refName,
      },
    });
    assert.equal(res.status, 0, `registry.sh index failed:\nstdout:\n${res.stdout}\nstderr:\n${res.stderr}`);
    const commands = readFileSync(logFile, "utf8").trim().split("\n").filter(Boolean);
    const createdTags = commands.map((line) => {
      const match = line.match(/buildx imagetools create -t (\S+)/);
      assert.ok(match, `unexpected docker invocation: ${line}`);
      return match[1];
    });
    return { stdout: res.stdout, createdTags };
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
}

test("stable semver tags publish version, latest, and immutable build tag", () => {
  for (const [refName, version] of [
    ["v5.0.0", "5.0.0"],
    ["v5.0.1", "5.0.1"],
    ["v5.1.0", "5.1.0"],
  ]) {
    const build = `${version}-ci100.1-gabcdef123456`;
    const { stdout, createdTags } = runIndex({
      refType: "tag",
      refName,
      builds: [`ontoplato-workbench=${build}`],
    });
    assert.deepEqual(createdTags, [
      `ghcr.io/ontomato-ai/ontoplato-workbench:${build}`,
      `ghcr.io/ontomato-ai/ontoplato-workbench:${version}`,
      "ghcr.io/ontomato-ai/ontoplato-workbench:latest",
    ]);
    assert.match(stdout, new RegExp(`CI_PUBLISH_RESULT=published image=ontoplato-workbench tags=${version},latest,${build}`));
  }
});

test("prerelease tags never publish latest while keeping numbered prerelease aliases", () => {
  const cases = [
    { refName: "v5.0.0-preview.7", expectedMoving: ["5.0.0-preview.7", "5.0.0-preview"] },
    { refName: "v5.1.0-rc.1", expectedMoving: ["5.1.0-rc.1", "5.1.0-rc"] },
    { refName: "v5.1.0-alpha.1", expectedMoving: ["5.1.0-alpha.1", "5.1.0-alpha"] },
    { refName: "v5.1.0-beta.2", expectedMoving: ["5.1.0-beta.2", "5.1.0-beta"] },
    { refName: "v5.1.0-rc", expectedMoving: ["5.1.0-rc"] },
    { refName: "v5.1.0-rc1", expectedMoving: ["5.1.0-rc1"] },
  ];

  for (const { refName, expectedMoving } of cases) {
    const build = "5.1.0-dev-ci100.1-gabcdef123456";
    const { stdout, createdTags } = runIndex({
      refType: "tag",
      refName,
      builds: [`ontoplato-workbench=${build}`],
    });
    assert.deepEqual(createdTags, [
      `ghcr.io/ontomato-ai/ontoplato-workbench:${build}`,
      ...expectedMoving.map((tag) => `ghcr.io/ontomato-ai/ontoplato-workbench:${tag}`),
    ]);
    assert.ok(
      !createdTags.some((tag) => tag.endsWith(":latest")),
      `prerelease tag ${refName} must not publish :latest`,
    );
    assert.match(
      stdout,
      new RegExp(`CI_PUBLISH_RESULT=published image=ontoplato-workbench tags=${expectedMoving.join(",")},${build}`),
    );
  }
});

test("develop pushes publish edge and ci/** rehearsals publish only the immutable build tag", () => {
  const devBuild = "5.0.1-dev-ci101.1-gabcdef123456";
  const dev = runIndex({
    refType: "branch",
    refName: "develop",
    builds: [`ontoplato-workbench=${devBuild}`],
  });
  assert.deepEqual(dev.createdTags, [
    `ghcr.io/ontomato-ai/ontoplato-workbench:${devBuild}`,
    "ghcr.io/ontomato-ai/ontoplato-workbench:edge",
  ]);
  assert.match(dev.stdout, new RegExp(`CI_PUBLISH_RESULT=published image=ontoplato-workbench tags=edge,${devBuild}`));

  const ci = runIndex({
    refType: "branch",
    refName: "ci/rehearsal",
    builds: [`ontoplato-workbench=${devBuild}`],
  });
  assert.deepEqual(ci.createdTags, [`ghcr.io/ontomato-ai/ontoplato-workbench:${devBuild}`]);
  assert.match(ci.stdout, new RegExp(`CI_PUBLISH_RESULT=rehearsed image=ontoplato-workbench tags=${devBuild}`));
});
