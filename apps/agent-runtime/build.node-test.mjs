import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";
import yaml from "yaml";
import { app } from "./build.mjs";
import {
  ADAPTERS_RELATIVE_DIR,
  CONFORMANCE_TEST_FILE,
  discoverEngineAssemblies,
  installEngineBinaries,
  prepareEngineIntegrationTests,
  stageEngineInstallers,
  stageEnginePayloads,
} from "../../scripts/agent-runtime/engines.mjs";
import { productionGraph } from "../../scripts/workbench/production-graph.mjs";

test("build prepares an empty context before adding Python requirements and invoking Docker", async (t) => {
  const {
    cpSync,
    mkdirSync,
    mkdtempSync,
    realpathSync,
    rmSync,
    writeFileSync,
  } = await import("node:fs");
  const { dirname } = await import("node:path");
  const { tmpdir } = await import("node:os");
  const { execFileSync, spawnSync } = await import("node:child_process");
  const temporary = realpathSync(
    mkdtempSync(join(tmpdir(), "runtime-build-order-")),
  );
  t.after(() => rmSync(temporary, { recursive: true, force: true }));
  const root = join(temporary, "ontoplato");
  const files = [
    "package.json",
    "pnpm-workspace.yaml",
    "pnpm-lock.yaml",
    "pom.xml",
    "LICENSE",
    "NOTICE",
    "apps/agent-runtime/build.mjs",
    "apps/agent-runtime/Dockerfile",
    "apps/agent-runtime/sandbox-policy",
    "apps/agent-runtime/package.json",
    "apps/agent-runtime/src/index.ts",
    "packages/agent-runtime/package.json",
    "packages/agent-runtime/src/adapters",
    "packages/agent-runtime/src/worker-launch.py",
    "packages/agent-runtime/requirements-py310.txt",
    "packages/contracts/package.json",
    "scripts/apt-install.sh",
    "scripts/github-download.sh",
    "scripts/build-support.mjs",
    "scripts/pnpm-workspace-context.mjs",
    "scripts/third_party_notices.py",
    "scripts/agent-runtime/engines.mjs",
    ...[
      "install-runtime",
      "runtime-layout",
      "production-graph",
      "stage-app",
    ].map((name) => `scripts/workbench/${name}.mjs`),
  ];
  for (const file of files) {
    mkdirSync(dirname(join(root, file)), { recursive: true });
    cpSync(join(app.repoRoot, file), join(root, file), {
      recursive: true,
      filter: (source) => !source.split("/").includes("node_modules"),
    });
  }
  writeFileSync(join(root, ".gitignore"), ".build/\nnode_modules/\n");
  const git = (...args) =>
    execFileSync("git", ["-C", root, ...args], { encoding: "utf8" });
  git("init", "-q");
  git("add", ".");
  git(
    "-c",
    "user.name=fixture",
    "-c",
    "user.email=fixture@example.invalid",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "core.hooksPath=",
    "commit",
    "-qm",
    "fixture",
  );

  // Execute the real CLI/build()/staging helpers. Only Docker is replaced, inside
  // this subprocess, so the test neither builds an image nor touches a daemon.
  const fakeDocker = join(temporary, "fake-docker.mjs");
  const log = join(temporary, "docker.json");
  writeFileSync(
    fakeDocker,
    `
import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
const nativeSpawn = childProcess.spawnSync;
const calls = [];
let built;
childProcess.spawnSync = (command, args, options) => {
  if (command !== "docker") return nativeSpawn(command, args, options);
  const call = { args };
  let stdout = "";
  if (args[0] === "buildx" && args[1] === "build") {
    const context = args.at(-1);
    const labels = Object.fromEntries(args.flatMap((arg, i) => arg === "--label" ? [[args[i + 1].slice(0, args[i + 1].indexOf("=")), args[i + 1].slice(args[i + 1].indexOf("=") + 1)]] : []));
    call.labels = labels;
    call.context = {
      inputs: JSON.parse(readFileSync(join(context, "inputs.json"), "utf8")),
      requirements: readFileSync(join(context, "requirements-py310.txt"), "utf8"),
      installers: JSON.parse(readFileSync(join(context, "engine-installers/manifest.json"), "utf8")),
      hasEnginesTool: existsSync(join(context, "tools/agent-runtime/engines.mjs")),
      downloads: readdirSync(join(context, "downloads")).sort(),
      launcher: readFileSync(join(context, "workspace/packages/agent-runtime/src/worker-launch.py"), "utf8"),
      stale: existsSync(join(context, "stale-marker")),
    };
    built = { Os: "linux", Architecture: args[args.indexOf("--platform") + 1].split("/")[1], Config: { Labels: labels } };
  } else if (args[0] === "image" && args[1] === "inspect" && built) {
    stdout = JSON.stringify([built]);
  } else throw new Error("Unexpected Docker call: " + args.join(" "));
  calls.push(call);
  writeFileSync(process.env.RUNTIME_BUILD_TEST_LOG, JSON.stringify(calls));
  return { status: 0, stdout, stderr: "" };
};
syncBuiltinESMExports();
`,
  );
  const context = join(root, ".build/contexts/agent-runtime/arm64/image");
  const assemblies = discoverEngineAssemblies(root);
  assert.ok(assemblies.length > 0, "expected at least one adapter assembly manifest");
  // Prefetched artifacts are named by SHA256; only the pinned ones enter the context.
  const prefetched = join(temporary, "prefetched");
  mkdirSync(prefetched);
  const expectedDownloads = [];
  for (const { dir, manifest } of assemblies) {
    if (!manifest.pinnedLock) continue;
    const match = readFileSync(join(dir, manifest.pinnedLock), "utf8").match(
      /^arm64 \S+ ([0-9a-f]{64}) /m,
    );
    assert.ok(match, `expected arm64 entry in ${manifest.id}/${manifest.pinnedLock}`);
    expectedDownloads.push(match[1]);
    writeFileSync(join(prefetched, match[1]), manifest.id);
  }
  expectedDownloads.sort();
  writeFileSync(join(prefetched, "f".repeat(64)), "unrelated");

  for (let attempt = 0; attempt < 2; attempt++) {
    mkdirSync(context, { recursive: true });
    writeFileSync(join(context, "stale-marker"), "previous build");
    const result = spawnSync(
      process.execPath,
      [
        "--import",
        fakeDocker,
        join(root, "apps/agent-runtime/build.mjs"),
        "--arch",
        "arm64",
      ],
      {
        cwd: root,
        encoding: "utf8",
        env: {
          ...process.env,
          DOCKER_API_VERSION: "1.49",
          RUNTIME_BUILD_TEST_LOG: log,
          PINNED_DOWNLOADS_DIR: prefetched,
        },
      },
    );
    assert.equal(
      result.status,
      0,
      result.error?.message || result.stderr || result.stdout,
    );
    const calls = JSON.parse(readFileSync(log, "utf8"));
    const build = calls.find(
      (call) => call.args[0] === "buildx" && call.args[1] === "build",
    );
    assert.ok(build, JSON.stringify(calls.map((call) => call.args.slice(0, 2))));
    assert.equal(build.args.at(-1), context);
    assert.equal(build.context.stale, false);
    assert.equal(build.context.inputs.appImporter, "apps/agent-runtime");
    assert.equal(
      build.context.inputs.yamlProvider,
      "@ontomato/agent-runtime",
    );
    assert.equal(build.context.inputs.web, false);
    assert.equal(build.context.hasEnginesTool, true);
    assert.deepEqual(
      build.context.installers,
      assemblies
        .filter(({ manifest }) => manifest.downloadInstall)
        .map(({ manifest }) => ({
          id: manifest.id,
          targetDir: manifest.targetDir,
          script: manifest.downloadInstall.script,
        })),
    );
    for (const { manifest } of assemblies) {
      assert.equal(
        build.labels[`io.ontomato.agent-runtime.${manifest.id}`],
        manifest.version,
      );
      if (manifest.downloadInstall) {
        for (const file of manifest.downloadInstall.files) {
          assert.equal(
            existsSync(join(context, "engine-installers", manifest.id, file)),
            true,
            `missing staged installer file ${manifest.id}/${file}`,
          );
        }
      }
    }
    assert.deepEqual(build.context.downloads, expectedDownloads);
    assert.equal(
      build.context.requirements,
      readFileSync(
        join(app.repoRoot, "packages/agent-runtime/requirements-py310.txt"),
        "utf8",
      ),
    );
    assert.equal(
      build.context.launcher,
      readFileSync(
        join(app.repoRoot, "packages/agent-runtime/src/worker-launch.py"),
        "utf8",
      ),
    );
  }
  await import(pathToFileURL(join(context, "tools/workbench/stage-app.mjs")).href);
});

test("runtime production closure excludes adapter packages and adapter manifests match pinned metadata", () => {
  const lock = yaml.parse(
    readFileSync(join(app.repoRoot, "pnpm-lock.yaml"), "utf8"),
  );
  const manifests = Object.fromEntries(
    Object.keys(lock.importers).map((importer) => [
      importer,
      JSON.parse(
        readFileSync(join(app.repoRoot, importer, "package.json"), "utf8"),
      ),
    ]),
  );
  const assemblies = discoverEngineAssemblies(app.repoRoot);
  assert.ok(assemblies.length > 0);

  for (const arch of ["x64", "arm64"]) {
    const graph = productionGraph(lock, app.appImporter, manifests, arch);
    const bindings = Object.keys(graph.bindings);
    assert.ok(bindings.includes("apps/agent-runtime"));
    assert.deepEqual(
      bindings.filter((binding) => binding.startsWith("apps/")),
      ["apps/agent-runtime"],
    );
    assert.deepEqual(
      bindings.filter((binding) => binding.startsWith(`${ADAPTERS_RELATIVE_DIR}/`)),
      [],
    );
  }

  for (const { dir, relativeDir, manifest } of assemblies) {
    if (manifest.npmPackage) {
      const adapterManifest = manifests[relativeDir];
      assert.ok(adapterManifest, `expected ${relativeDir} to be a pnpm workspace importer`);
      assert.equal(adapterManifest.dependencies?.[manifest.npmPackage], manifest.version);
      assert.ok(
        Object.keys(lock.packages).some((key) =>
          key.startsWith(`${manifest.npmPackage}@${manifest.version}`),
        ),
        `expected ${manifest.npmPackage}@${manifest.version} in pnpm-lock.yaml`,
      );
    }
    if (manifest.pinnedLock) {
      const text = readFileSync(join(dir, manifest.pinnedLock), "utf8");
      const escaped = manifest.version.replaceAll(".", "\\.");
      assert.match(text, new RegExp(`^amd64 ${escaped} [0-9a-f]{64} https://`, "m"));
      assert.match(text, new RegExp(`^arm64 ${escaped} [0-9a-f]{64} https://`, "m"));
    }
    for (const file of manifest.payloadFiles ?? []) {
      assert.equal(existsSync(join(dir, file)), true, `missing payload file ${relativeDir}/${file}`);
    }
    for (const src of Object.values(manifest.licenses ?? {})) {
      assert.equal(existsSync(join(dir, src)), true, `missing license file ${relativeDir}/${src}`);
    }
    for (const notice of manifest.notices ?? []) {
      assert.equal(
        notice.includes(manifest.version),
        false,
        `notice in ${relativeDir}/assembly.json must reference {{version}} instead of hardcoding ${manifest.version}`,
      );
    }
    if (manifest.stageScript) {
      assert.equal(
        existsSync(join(dir, manifest.stageScript)),
        true,
        `missing stage script ${relativeDir}/${manifest.stageScript}`,
      );
    }
    if (manifest.downloadInstall) {
      for (const file of [manifest.downloadInstall.script, ...manifest.downloadInstall.files]) {
        assert.equal(existsSync(join(dir, file)), true, `missing installer file ${relativeDir}/${file}`);
      }
    }
    if (manifest.integrationTest) {
      assert.equal(
        Boolean(manifest.integrationTest.binaryEnv),
        Boolean(manifest.integrationTest.binaryPath),
        `integrationTest in ${relativeDir}/assembly.json must pair binaryEnv with binaryPath`,
      );
      if (manifest.integrationTest.testFile) {
        assert.equal(
          existsSync(join(app.repoRoot, "packages/agent-runtime", manifest.integrationTest.testFile)),
          true,
          `missing integration test ${manifest.integrationTest.testFile}`,
        );
      }
    }
  }
  assert.equal(app.appImporter, "apps/agent-runtime");
  assert.equal(app.component, "ontomato-agent-runtime");
});

test("source staging accepts an app without a web bundle and preserves adapter license files", async (t) => {
  const { mkdtempSync, mkdirSync, rmSync, writeFileSync } = await import(
    "node:fs"
  );
  const { tmpdir } = await import("node:os");
  const { assembleAppStage } = await import(
    "../../scripts/workbench/stage-app.mjs"
  );
  const root = mkdtempSync(join(tmpdir(), "runtime-stage-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const absolute = join(root, "app");
  mkdirSync(join(absolute, "src/adapters/fixture"), { recursive: true });
  writeFileSync(
    join(absolute, "package.json"),
    JSON.stringify({ name: "fixture" }),
  );
  writeFileSync(join(absolute, "src/adapters/fixture/UPSTREAM-LICENSE"), "MIT fixture");
  assembleAppStage({
    root,
    stageRoot: join(root, "stage"),
    storeRoot: join(root, "store"),
    record: { appImporter: "app", web: false },
    platform: "linux/arm64",
    lock: {
      lockfileVersion: "9.0",
      importers: { app: {} },
      packages: {},
      snapshots: {},
    },
    members: [{ path: "app", absolute, manifest: { name: "fixture" } }],
    selected: [{ path: "app" }],
  });
  assert.equal(
    readFileSync(join(root, "stage/app/src/adapters/fixture/UPSTREAM-LICENSE"), "utf8"),
    "MIT fixture",
  );
  assert.equal(existsSync(join(root, "stage/dist/web")), false);
});

test("engine assembly helpers stage installers, binaries, payloads, licenses, and notices generically", async (t) => {
  const { mkdtempSync, mkdirSync, rmSync, writeFileSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const root = mkdtempSync(join(tmpdir(), "runtime-engines-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));

  const alphaDir = join(root, ADAPTERS_RELATIVE_DIR, "alpha");
  mkdirSync(alphaDir, { recursive: true });
  writeFileSync(
    join(alphaDir, "assembly.json"),
    JSON.stringify({
      id: "alpha",
      version: "2.0.0",
      targetDir: "ontomato-alpha",
      pinnedLock: "sources.lock",
      downloadInstall: { script: "install.sh", files: ["install.sh", "sources.lock"] },
      payloadFiles: ["launch.mjs"],
      licenses: { "alpha-license.txt": "UPSTREAM-LICENSE" },
      notices: ["Alpha {{version}}: /app/licenses/alpha-license.txt"],
    }),
  );
  writeFileSync(join(alphaDir, "sources.lock"), `arm64 2.0.0 ${"a".repeat(64)} https://example.com/a.tgz\n`);
  writeFileSync(
    join(alphaDir, "install.sh"),
    '#!/bin/sh\nset -eu\nmkdir -p "$2/bin"\nprintf "%s" "$1" > "$2/bin/alpha"\n',
  );
  writeFileSync(join(alphaDir, "launch.mjs"), "export default 1;\n");
  writeFileSync(join(alphaDir, "UPSTREAM-LICENSE"), "Alpha License");

  const betaDir = join(root, ADAPTERS_RELATIVE_DIR, "beta");
  mkdirSync(betaDir, { recursive: true });
  writeFileSync(
    join(betaDir, "assembly.json"),
    JSON.stringify({
      id: "beta",
      version: "3.1.0",
      targetDir: "ontomato-beta",
      stageScript: "stage.mjs",
      licenses: { "beta-license.txt": "UPSTREAM-LICENSE" },
      notices: ["Beta {{version}}: /app/licenses/beta-license.txt"],
    }),
  );
  writeFileSync(join(betaDir, "UPSTREAM-LICENSE"), "Beta License");
  writeFileSync(
    join(betaDir, "stage.mjs"),
    `import { appendFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
const [targetDir, licensesDir, noticesFile] = process.argv.slice(2);
writeFileSync(join(targetDir, "entry.mjs"), "export const beta = true;\\n");
writeFileSync(join(licensesDir, "beta-dep.txt"), "Dep License");
appendFileSync(noticesFile, "beta-dep 1.0.0 (MIT): /app/licenses/beta-dep.txt\\n");
`,
  );

  const installersDir = join(root, "out-installers");
  const { pinnedLocks } = stageEngineInstallers(root, installersDir);
  assert.deepEqual(pinnedLocks, [`${ADAPTERS_RELATIVE_DIR}/alpha/sources.lock`]);

  const binLibDir = join(root, "out-bin-lib");
  installEngineBinaries(installersDir, binLibDir, "arm64");
  assert.equal(readFileSync(join(binLibDir, "ontomato-alpha/bin/alpha"), "utf8"), "arm64");

  const payloadDir = join(root, "out-payload");
  stageEnginePayloads(root, payloadDir);
  assert.equal(readFileSync(join(payloadDir, "lib/ontomato-alpha/launch.mjs"), "utf8"), "export default 1;\n");
  assert.equal(readFileSync(join(payloadDir, "lib/ontomato-beta/entry.mjs"), "utf8"), "export const beta = true;\n");
  assert.equal(readFileSync(join(payloadDir, "licenses/alpha-license.txt"), "utf8"), "Alpha License");
  assert.equal(readFileSync(join(payloadDir, "licenses/beta-license.txt"), "utf8"), "Beta License");
  assert.equal(readFileSync(join(payloadDir, "licenses/beta-dep.txt"), "utf8"), "Dep License");
  assert.equal(
    readFileSync(join(payloadDir, "system-notices.txt"), "utf8"),
    [
      "Alpha 2.0.0: /app/licenses/alpha-license.txt",
      "Beta 3.1.0: /app/licenses/beta-license.txt",
      "beta-dep 1.0.0 (MIT): /app/licenses/beta-dep.txt",
      "",
    ].join("\n"),
  );
});

test("engine integration test preparation installs manifest binaries, exports env vars, and appends shared conformance", async (t) => {
  const { mkdtempSync, mkdirSync, rmSync, writeFileSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const root = mkdtempSync(join(tmpdir(), "runtime-engine-tests-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));

  const alphaDir = join(root, ADAPTERS_RELATIVE_DIR, "alpha");
  mkdirSync(alphaDir, { recursive: true });
  writeFileSync(
    join(alphaDir, "assembly.json"),
    JSON.stringify({
      id: "alpha",
      version: "1.0.0",
      targetDir: "ontomato-alpha",
      downloadInstall: { script: "install.sh", files: ["install.sh"] },
      integrationTest: {
        binaryEnv: "ONTO_TEST_ALPHA",
        binaryPath: "bin/alpha",
        testFile: "src/__tests__/alpha.integration.test.ts",
      },
    }),
  );
  writeFileSync(
    join(alphaDir, "install.sh"),
    '#!/bin/sh\nset -eu\nmkdir -p "$2/bin"\nprintf "%s" "$1" > "$2/bin/alpha"\n',
  );

  const gammaDir = join(root, ADAPTERS_RELATIVE_DIR, "gamma");
  mkdirSync(gammaDir, { recursive: true });
  writeFileSync(
    join(gammaDir, "assembly.json"),
    JSON.stringify({
      id: "gamma",
      version: "1.0.0",
      targetDir: "ontomato-gamma",
      downloadInstall: { script: "install.sh", files: ["install.sh"] },
      integrationTest: {
        binaryEnv: "ONTO_TEST_GAMMA",
        binaryPath: "bin/gamma",
      },
    }),
  );
  writeFileSync(
    join(gammaDir, "install.sh"),
    '#!/bin/sh\nset -eu\nmkdir -p "$2/bin"\nprintf "%s" "$1" > "$2/bin/gamma"\n',
  );

  const conformancePath = join(root, "packages/agent-runtime", CONFORMANCE_TEST_FILE);
  mkdirSync(join(root, "packages/agent-runtime/src/__tests__"), { recursive: true });
  writeFileSync(conformancePath, "// fixture\n");

  const betaDir = join(root, ADAPTERS_RELATIVE_DIR, "beta");
  const npmFixture = join(root, "npm-fixture");
  mkdirSync(betaDir, { recursive: true });
  mkdirSync(npmFixture);
  writeFileSync(join(npmFixture, "package.json"), JSON.stringify({
    name: "engine-fixture", version: "1.0.0", bin: { beta: "beta.mjs" },
  }));
  writeFileSync(join(npmFixture, "beta.mjs"), "#!/usr/bin/env node\n");
  writeFileSync(join(betaDir, "assembly.json"), JSON.stringify({
    id: "beta",
    version: "1.0.0",
    targetDir: "ontomato-beta",
    integrationTest: {
      npmInstall: { "engine-fixture": `file:${npmFixture}` },
      binaryEnv: "ONTO_TEST_BETA",
      binaryPath: "node_modules/.bin/beta",
    },
  }));

  const tempBase = join(root, "tmp");
  const npmHome = join(root, "npm-home");
  mkdirSync(npmHome);
  const options = { arch: "amd64", tempBase, env: { HOME: npmHome, PATH: process.env.PATH } };
  const prepared = prepareEngineIntegrationTests(root, options);
  assert.equal(prepared.env.LITELLM_LOCAL_MODEL_COST_MAP, "true");
  assert.equal(prepared.env.ONTO_TEST_ALPHA, join(tempBase, "ontomato-alpha/bin/alpha"));
  assert.equal(prepared.env.ONTO_TEST_BETA, join(tempBase, "ontomato-beta/node_modules/.bin/beta"));
  assert.equal(existsSync(join(tempBase, "ontomato-beta/.npm-cache")), false);
  assert.equal(prepared.env.ONTO_TEST_GAMMA, join(tempBase, "ontomato-gamma/bin/gamma"));
  assert.deepEqual(stageEngineInstallers(root, join(root, "image-installers")).assemblies.map(({ id }) => id),
    ["alpha", "beta", "gamma"]);
  assert.equal(existsSync(join(root, "image-installers/beta")), false);
  assert.equal(existsSync(join(root, "image-installers/manifest.json")), true);
  assert.deepEqual(prepared.testFiles, [
    "src/__tests__/alpha.integration.test.ts",
    CONFORMANCE_TEST_FILE,
  ]);

  writeFileSync(join(gammaDir, "install.sh"), "#!/bin/sh\nset -eu\n");
  assert.throws(
    () => prepareEngineIntegrationTests(root, options),
    /Engine "gamma" installer did not produce/,
  );
});

test("notice generation sees the same production store that enters the final image", async (t) => {
  const { mkdtempSync, mkdirSync, rmSync, writeFileSync } = await import(
    "node:fs"
  );
  const { tmpdir } = await import("node:os");
  const { execFileSync } = await import("node:child_process");
  const { installedLicenseReport } = await import(
    "../../scripts/workbench/install-runtime.mjs"
  );
  const root = mkdtempSync(join(tmpdir(), "runtime-notices-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const runtime = join(root, "opt/runtime");
  const sdk =
    "node_modules/.pnpm/@anthropic-ai+sdk@0.129.0_zod@3.25.76/node_modules/@anthropic-ai/sdk";
  mkdirSync(join(runtime, sdk), { recursive: true });
  writeFileSync(
    join(runtime, sdk, "package.json"),
    JSON.stringify({
      name: "@anthropic-ai/sdk",
      version: "0.129.0",
      license: "MIT",
    }),
  );
  writeFileSync(join(runtime, sdk, "LICENSE"), "Actual installed SDK license");
  const raw = {
    MIT: [
      {
        name: "@anthropic-ai/sdk",
        versions: ["0.129.0"],
        paths: [join(runtime, sdk)],
      },
      {
        name: "uninstalled-optional-provider",
        versions: ["1.0.0"],
        paths: [join(runtime, "missing-provider")],
      },
    ],
  };
  const report = installedLicenseReport(raw, runtime, {
    "@anthropic-ai/sdk@0.129.0(zod@3.25.76)": sdk,
  });
  writeFileSync(join(root, "report.json"), JSON.stringify(report));
  execFileSync(
    "python3",
    [
      "-B",
      join(app.repoRoot, "scripts/third_party_notices.py"),
      join(root, "notices.txt"),
      "--npm",
      join(root, "report.json"),
    ],
    { input: "Node fixture\n" },
  );
  const text = readFileSync(join(root, "notices.txt"), "utf8");
  assert.match(text, /Actual installed SDK license/);
  assert.doesNotMatch(text, /uninstalled-optional-provider/);
});
