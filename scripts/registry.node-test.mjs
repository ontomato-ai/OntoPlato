import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const REGISTRY_SCRIPT = join(ROOT, "scripts", "registry.sh");
const RETRY_SCRIPT = join(ROOT, "scripts", "ci-retry-ghcr.sh");

function git(cwd, args) {
  const result = spawnSync("git", args, {
    cwd,
    encoding: "utf8",
    env: {
      ...process.env,
      GIT_AUTHOR_NAME: "Test",
      GIT_AUTHOR_EMAIL: "test@example.com",
      GIT_COMMITTER_NAME: "Test",
      GIT_COMMITTER_EMAIL: "test@example.com",
    },
  });
  assert.equal(result.status, 0, `git ${args.join(" ")} failed:\n${result.stdout}\n${result.stderr}`);
  return result.stdout.trim();
}

function createFixtureRepo(t, { docContent = "Clean documentation.\n" } = {}) {
  const temp = mkdtempSync(join(tmpdir(), "ontoplato-registry-test-"));
  t.after(() => rmSync(temp, { recursive: true, force: true }));

  const repo = join(temp, "repo");
  const binDir = join(temp, "bin");
  const logFile = join(temp, "docker-calls.log");
  mkdirSync(join(repo, "scripts"), { recursive: true });
  mkdirSync(join(repo, "docs"), { recursive: true });
  mkdirSync(binDir, { recursive: true });

  copyFileSync(REGISTRY_SCRIPT, join(repo, "scripts", "registry.sh"));
  copyFileSync(RETRY_SCRIPT, join(repo, "scripts", "ci-retry-ghcr.sh"));
  writeFileSync(join(repo, "docs", "guide.md"), docContent);

  const dockerStub = join(binDir, "docker");
  writeFileSync(
    dockerStub,
    `#!/usr/bin/env bash
set -euo pipefail
if [[ "$3" == inspect ]]; then
  [[ "$6" == *:5.0.0-rc.10 && "$6" != *"$MISSING_IMAGE:"* ]] || exit 1
  build="5.0.0-ci101.1-g$(git rev-parse HEAD | cut -c1-12)"
  echo "sha256:${"a".repeat(64)} linux/amd64 $build linux/arm64 $build"
  exit
fi
printf '%s\\n' "$*" >> "${logFile}"
`,
  );
  chmodSync(dockerStub, 0o755);

  git(repo, ["init", "-q"]);
  git(repo, ["add", "."]);
  git(repo, ["commit", "-q", "-m", "base"]);
  const baseSha = git(repo, ["rev-parse", "HEAD"]);

  // main starts at base
  git(repo, ["update-ref", "refs/remotes/origin/main", baseSha]);

  // release/5.0 advances one commit ahead of main
  git(repo, ["checkout", "-q", "-b", "release/5.0"]);
  writeFileSync(join(repo, "release.txt"), "rc fix\n");
  git(repo, ["add", "release.txt"]);
  git(repo, ["commit", "-q", "-m", "rc fix"]);
  const releaseSha = git(repo, ["rev-parse", "HEAD"]);
  git(repo, ["update-ref", "refs/remotes/origin/release/5.0", releaseSha]);

  // develop advances one commit ahead of release/5.0
  git(repo, ["checkout", "-q", "-b", "develop"]);
  writeFileSync(join(repo, "dev.txt"), "daily work\n");
  git(repo, ["add", "dev.txt"]);
  git(repo, ["commit", "-q", "-m", "daily work"]);
  const developSha = git(repo, ["rev-parse", "HEAD"]);
  git(repo, ["update-ref", "refs/remotes/origin/develop", developSha]);

  function runScript(subcommand, { refType, refName, checkout = developSha, builds = [], missingImage = "none", expectStatus = 0 }) {
    git(repo, ["checkout", "-q", "--detach", checkout]);
    rmSync(logFile, { force: true });
    const outputFile = join(temp, "github-output.txt");
    rmSync(outputFile, { force: true });
    const result = spawnSync("bash", [join(repo, "scripts", "registry.sh"), subcommand], {
      input: builds.join("\n") + "\n",
      cwd: repo,
      encoding: "utf8",
      env: {
        ...process.env,
        PATH: `${binDir}:${process.env.PATH ?? ""}`,
        MISSING_IMAGE: missingImage,
        GITHUB_REF_TYPE: refType,
        GITHUB_REF_NAME: refName,
        GITHUB_OUTPUT: outputFile,
      },
    });
    assert.equal(
      result.status,
      expectStatus,
      `expected exit ${expectStatus}, got ${result.status}\nstdout:\n${result.stdout}\nstderr:\n${result.stderr}`,
    );
    const invocations = (rmSafeRead(logFile))
      .split(/\r?\n/)
      .filter(Boolean)
      .map((line) => {
        const match = line.match(/^buildx imagetools create -t (\S+) (.+)$/);
        assert.ok(match, `unexpected docker invocation: ${line}`);
        return { target: match[1], sources: match[2].trim().split(/\s+/) };
      });
    const createdTags = invocations.map((entry) => entry.target);
    const outputs = Object.fromEntries(
      rmSafeRead(outputFile)
        .split(/\r?\n/)
        .filter(Boolean)
        .map((line) => line.split("=", 2)),
    );
    return { stdout: result.stdout, stderr: result.stderr, createdTags, invocations, outputs };
  }

  return { repo, baseSha, releaseSha, developSha, runScript };
}

function rmSafeRead(path) {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return "";
  }
}

test("Images publishes the Data Governance DAG image and Compose keeps it in Watchtower scope", () => {
  const registry = readFileSync(REGISTRY_SCRIPT, "utf8");
  assert.match(registry, /"data-gov-dag ontoplato-data-gov-dag ontoplato-data-gov-dag"/);
  const compose = readFileSync(join(ROOT, "deploy", "docker-compose.datagov.yml"), "utf8");
  const service = compose.match(/ {2}datagov-sync-dag:\n([\s\S]*?)(?=\n {2}[a-z][a-z0-9-]*:|\nvolumes:)/)?.[1] ?? "";
  assert.match(service, /ontoplato-data-gov-dag:\$\{ONTOMATO_VERSION/);
  assert.match(service, /labels: \*datagov-autoupdate-scope/);
  assert.doesNotMatch(service, /^\s+build:/m);
  const dockerfile = readFileSync(join(ROOT, "services", "sync-engine", "backend", "Dockerfile"), "utf8");
  assert.match(dockerfile, /FROM \$\{PYTHON_RUNTIME_IMAGE\} AS sync-engine/);
  assert.match(dockerfile, /FROM sync-engine AS data-gov-dag/);
  assert.match(dockerfile, /COPY --from=jdk \/opt\/java\/openjdk/);
  assert.match(dockerfile, /COPY --from=node \/usr\/local\/bin\/node/);
});

test("develop and feat/taxis publish independent amd64-only channels and ci/** rehearsals publish dual-arch build tags", (t) => {
  const { developSha, runScript } = createFixtureRepo(t);
  const build = "5.0.0-dev-ci100.1-gabcdef123456";

  const dev = runScript("index", {
    refType: "branch",
    refName: "develop",
    checkout: developSha,
    builds: [`ontoplato-workbench=${build}`],
  });
  assert.deepEqual(dev.invocations, [
    {
      target: `ghcr.io/ontomato-ai/ontoplato-workbench:${build}`,
      sources: [`ghcr.io/ontomato-ai/ontoplato-workbench:${build}-amd64`],
    },
    {
      target: "ghcr.io/ontomato-ai/ontoplato-workbench:dev",
      sources: [`ghcr.io/ontomato-ai/ontoplato-workbench:${build}`],
    },
  ]);
  assert.ok(!dev.createdTags.some((tag) => tag.endsWith(":edge")), "develop must not publish :edge");
  assert.match(dev.stdout, new RegExp(`CI_PUBLISH_RESULT=published image=ontoplato-workbench tags=dev,${build}`));

  const taxis = runScript("index", {
    refType: "branch",
    refName: "feat/taxis",
    checkout: developSha,
    builds: [`ontoplato-workbench=${build}`],
  });
  assert.deepEqual(taxis.invocations, [
    dev.invocations[0],
    {
      target: "ghcr.io/ontomato-ai/ontoplato-workbench:taxis",
      sources: [`ghcr.io/ontomato-ai/ontoplato-workbench:${build}`],
    },
  ]);

  const rehearsal = runScript("index", {
    refType: "branch",
    refName: "ci/rehearsal",
    checkout: developSha,
    builds: [`ontoplato-workbench=${build}`],
  });
  assert.deepEqual(rehearsal.invocations, [
    {
      target: `ghcr.io/ontomato-ai/ontoplato-workbench:${build}`,
      sources: [
        `ghcr.io/ontomato-ai/ontoplato-workbench:${build}-amd64`,
        `ghcr.io/ontomato-ai/ontoplato-workbench:${build}-arm64`,
      ],
    },
  ]);
  assert.match(rehearsal.stdout, new RegExp(`CI_PUBLISH_RESULT=rehearsed image=ontoplato-workbench tags=${build}`));
});

test("vX.Y.Z-rc.N tags on release/* pass guard and publish <version> + rc without touching latest", (t) => {
  const { releaseSha, runScript } = createFixtureRepo(t);
  const build = "5.0.0-ci101.1-gabcdef123456";

  const guarded = runScript("guard", {
    refType: "tag",
    refName: "v5.0.0-rc.1",
    checkout: releaseSha,
  });
  assert.deepEqual(guarded.outputs, { kind: "rc" });

  const published = runScript("index", {
    refType: "tag",
    refName: "v5.0.0-rc.1",
    checkout: releaseSha,
    builds: [`ontoplato-workbench=${build}`],
  });
  assert.deepEqual(published.invocations, [
    {
      target: `ghcr.io/ontomato-ai/ontoplato-workbench:${build}`,
      sources: [
        `ghcr.io/ontomato-ai/ontoplato-workbench:${build}-amd64`,
        `ghcr.io/ontomato-ai/ontoplato-workbench:${build}-arm64`,
      ],
    },
    {
      target: "ghcr.io/ontomato-ai/ontoplato-workbench:5.0.0-rc.1",
      sources: [`ghcr.io/ontomato-ai/ontoplato-workbench:${build}`],
    },
    {
      target: "ghcr.io/ontomato-ai/ontoplato-workbench:rc",
      sources: [`ghcr.io/ontomato-ai/ontoplato-workbench:${build}`],
    },
  ]);
  assert.ok(!published.createdTags.some((tag) => tag.endsWith(":latest")), "rc tag must not update :latest");
  assert.ok(!published.createdTags.some((tag) => tag.endsWith(":5.0.0-rc")), "rc tag must not publish unnumbered alias");
  assert.match(
    published.stdout,
    new RegExp(`CI_PUBLISH_RESULT=published image=ontoplato-workbench tags=5\\.0\\.0-rc\\.1,rc,${build}`),
  );
});

test("formal tags promote the last numbered RC on the same commit by digest", (t) => {
  const { repo, baseSha, releaseSha, runScript } = createFixtureRepo(t);
  const release = { refType: "tag", refName: "v5.0.0", checkout: baseSha };
  git(repo, ["tag", "v5.0.0-rc.9", releaseSha]);
  git(repo, ["tag", "-a", "v5.0.0-rc.10", baseSha, "-m", "candidate"]);

  assert.deepEqual(runScript("guard", release).outputs, { kind: "release" });
  const { invocations } = runScript("index", release);
  const workbench = "ghcr.io/ontomato-ai/ontoplato-workbench";
  const sources = [`${workbench}@sha256:${"a".repeat(64)}`];
  assert.deepEqual(invocations.filter(({ target }) => target.startsWith(workbench)), [
    { target: `${workbench}:5.0.0`, sources },
    { target: `${workbench}:latest`, sources },
  ]);
  assert.ok(invocations.every(({ target }) => /:(5\.0\.0|latest)$/.test(target)));

  const incomplete = runScript("index", { ...release, missingImage: "ontoplato-gateway", expectStatus: 1 });
  assert.deepEqual(incomplete.createdTags, []);
  git(repo, ["tag", "v5.0.0-rc.11", releaseSha]);
  const stale = runScript("index", { ...release, expectStatus: 1 });
  assert.match(stale.stderr, /v5\.0\.0-rc\.11/);
  assert.deepEqual(stale.createdTags, []);
});

test("release and rc tags on the wrong branch fail both guard and index without pushing tags", (t) => {
  const { releaseSha, developSha, runScript } = createFixtureRepo(t);
  const build = "5.0.0-ci103.1-gabcdef123456";

  // rc tag pointing to a commit only on develop (not on any release/*)
  const rcGuardFail = runScript("guard", {
    refType: "tag",
    refName: "v5.0.0-rc.2",
    checkout: developSha,
    expectStatus: 1,
  });
  assert.match(rcGuardFail.stderr, /origin\/release\/\*/);

  const rcIndexFail = runScript("index", {
    refType: "tag",
    refName: "v5.0.0-rc.2",
    checkout: developSha,
    builds: [`ontoplato-workbench=${build}`],
    expectStatus: 1,
  });
  assert.deepEqual(rcIndexFail.createdTags, []);

  // release tag pointing to a commit on release/5.0 that has not fast-forwarded main
  const relGuardFail = runScript("guard", {
    refType: "tag",
    refName: "v5.0.0",
    checkout: releaseSha,
    expectStatus: 1,
  });
  assert.match(relGuardFail.stderr, /origin\/main/);

  const relIndexFail = runScript("index", {
    refType: "tag",
    refName: "v5.0.0",
    checkout: releaseSha,
    builds: [`ontoplato-workbench=${build}`],
    expectStatus: 1,
  });
  assert.deepEqual(relIndexFail.createdTags, []);
});

test("unsupported v* tag shapes (including -preview.*) skip in guard and are refused by index", (t) => {
  const { baseSha, runScript } = createFixtureRepo(t);
  const build = "5.0.0-ci104.1-gabcdef123456";

  for (const refName of ["v5.0.0-preview.7", "v5.0.0-alpha.1", "v5.0.0-beta.1", "v5.0.0-rc"]) {
    const guarded = runScript("guard", {
      refType: "tag",
      refName,
      checkout: baseSha,
      expectStatus: 0,
    });
    assert.deepEqual(guarded.outputs, { kind: "unsupported" });

    const refused = runScript("index", {
      refType: "tag",
      refName,
      checkout: baseSha,
      builds: [`ontoplato-workbench=${build}`],
      expectStatus: 1,
    });
    assert.deepEqual(refused.createdTags, []);
  }
});

test("guard rejects docs that still link to develop on OntoPlato or Ontomato", (t) => {
  const { baseSha, runScript } = createFixtureRepo(t, {
    docContent: "See https://github.com/ontomato-ai/OntoPlato/blob/develop/README.md\n",
  });
  const failed = runScript("guard", {
    refType: "tag",
    refName: "v5.0.0",
    checkout: baseSha,
    expectStatus: 1,
  });
  assert.match(failed.stderr, /docs still link to develop/);
});
