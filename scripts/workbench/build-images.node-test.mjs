import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import {
  chmodSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { test } from "node:test";
import { checkBuiltinPanelSource } from "../../skills/en/ontoplato-panel-builder/scripts/panel-check.mjs";
import { buildStamp, sourceIdentity } from "../build-support.mjs";
import { buildWorkbenchImage, isFormalSdkRelease } from "./build-images.mjs";
import { collectMarketBuiltins } from "./market-builtins.mjs";
import { assembleAppStage, stageDirectory } from "./stage-app.mjs";
import { javaBuiltinApplications, stageBuiltinPanels } from "./builtin-panels.mjs";

const VERSION = "9.9.9-test";

const ownerOperationCatalogPath = "packages/data-engine-core/src/main/resources/paneloperations/owner-operation-catalog.generated.json";
const ownerOperationCatalog = { operations: [{ id: "fixture-operation" }], locales: { en: { "fixture.label": "Fixture" } } };
const ownerOperationCatalogs = {
  [ownerOperationCatalogPath]: ownerOperationCatalog,
};

function writeOwnerOperationCatalogs(root) {
  for (const [path, catalog] of Object.entries(ownerOperationCatalogs)) {
    const file = join(root, path);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, JSON.stringify(catalog));
  }
}

function repo(t, appName) {
  const dir = mkdtempSync(join(tmpdir(), "p4-wb-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const git = (args) => execFileSync("git", ["-C", dir, ...args], { stdio: "pipe" });
  git(["init"]);
  writeFileSync(join(dir, ".gitignore"), ".build/\n");
  writeFileSync(join(dir, "package.json"), '{"name":"fixture","private":true}\n');
  writeFileSync(join(dir, "pnpm-workspace.yaml"), "packages:\n  - 'apps/*'\n");
  writeFileSync(
    join(dir, "pnpm-lock.yaml"),
    `lockfileVersion: '9.0'
importers:
  apps/workbench:
    dependencies: {}
snapshots: {}
packages: {}
`,
  );
  writeFileSync(join(dir, "LICENSE"), "fixture license\n");
  writeFileSync(join(dir, "NOTICE"), "fixture notice\n");
  writeFileSync(
    join(dir, "pom.xml"),
    `<project><properties><revision>${VERSION}</revision></properties></project>\n`,
  );
  mkdirSync(join(dir, "docker/workbench"), { recursive: true });
  writeFileSync(
    join(dir, "docker/workbench/Dockerfile"),
    "ARG NODE_RUNTIME_IMAGE=docker.io/library/node:24.21.0-slim\n",
  );
  writeFileSync(join(dir, "docker/workbench/requirements.txt"), "numpy==1.26.4\npandas==1.5.3\n");
  writeFileSync(join(dir, "docker/workbench/launch.sh"), "#!/bin/sh\nexec node app\n");
  mkdirSync(join(dir, "apps/workbench"), { recursive: true });
  writeFileSync(
    join(dir, "apps/workbench/package.json"),
    `${JSON.stringify({ name: appName })}\n`,
  );
  mkdirSync(join(dir, "skills/en/ontoplato-app-builder"), { recursive: true });
  writeFileSync(join(dir, "skills/en/ontoplato-app-builder/SKILL.md"), appName);
  const taxis = join(dir, "services/taxis");
  mkdirSync(join(taxis, "backend/src"), { recursive: true });
  mkdirSync(join(taxis, "backend/migrations"));
  mkdirSync(join(taxis, "opc"));
  for (const name of ["package.json", "package-lock.json", "tsconfig.json", "tsconfig.build.json"]) {
    writeFileSync(join(taxis, "backend", name), "{}");
  }
  writeFileSync(join(taxis, "backend/.env"), "fixture");
  writeFileSync(join(taxis, "opc/operations.json"), "{}");
  writeFileSync(join(taxis, "opc/views.json"), "{}");
  const gewuSdkEntry = join(dir, "applications/data-governance/component-package/modeling/builtin/build-sdk-entry.mjs");
  mkdirSync(dirname(gewuSdkEntry), { recursive: true });
  writeFileSync(gewuSdkEntry, [
    "import { mkdirSync, writeFileSync } from 'node:fs';",
    "const out = 'packages/apps-sdk/src/generated';",
    "mkdirSync(out, { recursive: true });",
    "writeFileSync(out + '/gewu-modeling.js', 'export const GewuModelingWorkbench = {};\\n');",
    "writeFileSync(out + '/gewu-data-sync.js', 'export default {};\\n');",
    "writeFileSync(out + '/GewuDataSync.vue', '<template><div /></template>\\n');",
    "",
  ].join("\n"));
  writeOwnerOperationCatalogs(dir);
  const applications = join(dir, "packages/data-engine-core/src/main/resources/applications");
  mkdirSync(applications, { recursive: true });
  writeFileSync(join(applications, "fixture.json"), '{"id":"fixture"}');
  const identitySpi = join(dir, "packages/data-engine-core/src/main/java/io/ontomato/dataengine/identity/spi");
  mkdirSync(identitySpi, { recursive: true });
  writeFileSync(join(identitySpi, "IdentityPluginApi.java"), "public final class IdentityPluginApi {\n    public static final int VERSION = 1;\n}\n");
  const adapterSpi = join(dir, "packages/data-engine-core/src/main/java/io/ontomato/dataengine/dataAdapter");
  mkdirSync(adapterSpi, { recursive: true });
  writeFileSync(join(adapterSpi, "DataAdapterPluginApi.java"), "public final class DataAdapterPluginApi {\n    public static final int VERSION = 1;\n}\n");
  const engineContracts = join(dir, "packages/contracts/src");
  mkdirSync(engineContracts, { recursive: true });
  writeFileSync(join(engineContracts, "execution-engine-plugins.ts"), "export const EXECUTION_ENGINE_ADAPTER_API_VERSION = 1 as const;\n");
  const engineAdapters = join(dir, "packages/agent-runtime/src/adapters");
  mkdirSync(join(engineAdapters, "pi"), { recursive: true });
  mkdirSync(join(engineAdapters, "codex"), { recursive: true });
  writeFileSync(join(engineAdapters, "pi/index.ts"), "export default { id: 'pi' };\n");
  writeFileSync(join(engineAdapters, "codex/index.ts"), "export default { id: 'codex' };\n");
  git(["add", "."]);
  git(["-c", "user.name=wb", "-c", "user.email=wb@t", "commit", "-m", "init"]);
  return dir;
}

function head(dir) {
  return execFileSync("git", ["-C", dir, "rev-parse", "HEAD"], { encoding: "utf8" }).trim();
}

function descriptor(root, component = "workbench") {
  return {
    repoRoot: root,
    component,
    appImporter: "apps/workbench",
  };
}

const FAKE = `#!/usr/bin/env node
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
const args = process.argv.slice(2);
const dir = process.env.FAKE_DIR;
const mode = process.env.FAKE_MODE || "ok";
const imagesFile = join(dir, "images.json");
const images = existsSync(imagesFile) ? JSON.parse(readFileSync(imagesFile, "utf8")) : {};
const save = () => writeFileSync(imagesFile, JSON.stringify(images));

function platformArch() {
  const i = args.indexOf("--platform");
  if (i >= 0) return args[i + 1].split("/")[1];
  const m = /-(amd64|arm64)$/.exec(args[args.length - 1] || "");
  return m ? m[1] : "arm64";
}
const arch = platformArch();

mkdirSync(dir, { recursive: true });
appendFileSync(dir + "/args.jsonl", JSON.stringify(args) + "\\n");

if (args[0] === "version") {
  process.stdout.write("25.0.0\\n");
} else if (args[0] === "buildx") {
  if (mode === "fail-build") process.exit(1);
  const labels = {};
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--label") {
      const l = args[i + 1];
      const at = l.indexOf("=");
      labels[l.slice(0, at)] = l.slice(at + 1);
    }
  }
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "-t") images[args[i + 1]] = labels;
  }
  save();
} else if (args[0] === "image") {
  const tag = args[args.length - 1];
  const broken = mode === "fail-inspect";
  const stored = images[tag] || {};
  const labels = broken
    ? { "io.ontomato.component": "wrong", "org.opencontainers.image.version": "0.0.0" }
    : stored;
  process.stdout.write(JSON.stringify([{ Os: "linux", Architecture: arch, Config: { Labels: labels } }]));
}
`;

function fakeDocker(t, root) {
  const bin = join(root, ".build/fakebin");
  mkdirSync(bin, { recursive: true });
  writeFileSync(join(bin, "docker"), FAKE);
  chmodSync(join(bin, "docker"), 0o755);
  const state = join(root, ".build/fakestate");
  mkdirSync(state, { recursive: true });
  return { bin, state };
}

async function withDocker(env, fn) {
  const savedPath = process.env.PATH;
  const saved = {};
  for (const key of ["FAKE_DIR", "FAKE_MODE"]) saved[key] = process.env[key];
  process.env.PATH = `${env.bin}${delimiter}${savedPath}`;
  process.env.FAKE_DIR = env.state;
  if (env.mode) process.env.FAKE_MODE = env.mode;
  try {
    await fn();
  } finally {
    process.env.PATH = savedPath;
    for (const key of Object.keys(saved)) {
      if (saved[key] === undefined) delete process.env[key];
      else process.env[key] = saved[key];
    }
  }
}

function calls(state) {
  return readFileSync(join(state, "args.jsonl"), "utf8").trim().split("\n").map(JSON.parse);
}

test("only the --arch flag is accepted and answers help", async () => {
  await assert.rejects(() => buildWorkbenchImage({}, ["all", "--arch", "arm64"]), /Unknown argument: all/);
  await assert.rejects(() => buildWorkbenchImage({}, ["runtime", "--arch", "arm64"]), /Unknown argument: runtime/);
  await assert.rejects(() => buildWorkbenchImage({}, ["app", "--arch", "arm64"]), /Unknown argument: app/);
  await assert.rejects(() => buildWorkbenchImage({}, ["--pack-app", "--arch", "arm64"]), /Unknown argument: --pack-app/);
  await assert.rejects(() => buildWorkbenchImage({}, ["--pack-runtime", "--arch", "arm64"]), /Unknown argument: --pack-runtime/);
  await assert.rejects(() => buildWorkbenchImage({}, ["--bogus", "--arch", "arm64"]), /Unknown argument: --bogus/);
  await assert.rejects(() => buildWorkbenchImage({}, []), /Required --arch/);
  assert.equal(await buildWorkbenchImage({}, ["--help"]), undefined);
});

test("the stamp reflects the repo revision and any dirty file dirties it", (t) => {
  const root = repo(t, "@ontomato/workbench");
  const stamp = () => buildStamp(VERSION, sourceIdentity(root));
  assert.match(stamp(), new RegExp(`^${VERSION}-\\d{8}-\\d{6}-g${head(root).slice(0, 12)}$`));
  writeFileSync(join(root, "pnpm-lock.yaml"), "lockfileVersion: '9.0'\n# dirty\n");
  assert.match(stamp(), new RegExp(`^${VERSION}-\\d{8}-\\d{6}-g${head(root).slice(0, 12)}-dirty$`));
});

test("host-generated GeWu SDK sources do not dirty subsequent image stamps", () => {
  const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  for (const path of [
    "packages/apps-sdk/src/generated/gewu-modeling.js",
    "packages/apps-sdk/src/generated/gewu-data-sync.js",
    "packages/apps-sdk/src/generated/GewuDataSync.vue",
  ]) {
    const ignored = spawnSync("git", ["-C", root, "check-ignore", "-q", path]);
    assert.equal(ignored.status, 0, `${path} must stay ignored so later images in the same Images run keep a clean build stamp`);
  }
});

test("buildWorkbenchImage builds the final image, writes build-info.json, and tags deploy alias", async (t) => {
  const root = repo(t, "@ontomato/workbench");

  const docker = fakeDocker(t, root);
  await withDocker({ ...docker, mode: "ok" }, async () => {
    await buildWorkbenchImage(descriptor(root), ["--arch", "amd64"]);
  });
  assert.equal(readFileSync(join(root, ".build/contexts/workbench/amd64/image/assembly/skills/en/ontoplato-app-builder/SKILL.md"), "utf8"), "@ontomato/workbench");
  const build = calls(docker.state).find((argv) => argv.includes("buildx"));
  assert.ok(build.includes("--load"));
  assert.equal(build.some((arg) => arg.startsWith("WORKSPACE=")), false);
  assert.ok(build.includes("APPLICATION=@ontomato/workbench"));
  assert.ok(build.includes("TARGETPLATFORM=linux/amd64"));
  assert.ok(build.includes(`APPS_SDK_BUILD=${JSON.stringify({ release: false, product: "ontoplato" })}`));
  assert.ok(build.includes("org.opencontainers.image.version=" + VERSION));
  assert.ok(build.includes("io.ontomato.component=workbench"));
  const tags = build.filter((arg, i) => build[i - 1] === "-t");
  const versionTag = tags.find((tag) =>
    new RegExp(`^workbench:${VERSION}-\\d{8}-\\d{6}-g${head(root).slice(0, 12)}-amd64$`).test(tag),
  );
  assert.ok(versionTag, tags.join(","));
  assert.ok(tags.includes("workbench:deploy-amd64"), tags.join(","));
  const info = JSON.parse(readFileSync(join(root, ".build/contexts/workbench/amd64/image/build-info.json"), "utf8"));
  assert.equal(info.version, versionTag.slice("workbench:".length, -"-amd64".length));
  assert.deepEqual(info.sources, [{ id: "ontoplato", revision: head(root) }]);
  const builtins = JSON.parse(readFileSync(join(root, ".build/contexts/workbench/amd64/image/market-builtins.json"), "utf8"));
  assert.deepEqual(builtins, {
    builtins: [],
    targetPluginSpi: { identityApiVersion: 1, adapterApiVersion: 1, executionEngineApiVersion: 1 },
    builtinExecutionEngines: ["codex", "pi"],
  });

  // Staging context verification
  const ctx = join(root, ".build/contexts/workbench/amd64/image");
  assert.equal(existsSync(join(ctx, "taxis/.env")), false);
  for (const rel of [
    "taxis/package-lock.json",
    "workspace/services/taxis/opc/operations.json",
    "workspace/services/taxis/opc/views.json",
    "sources/package.json",
    "sources/apps/workbench/package.json",
    "workspace/apps/workbench/package.json",
    "inputs.json",
    "build-info.json",
    "market-builtins.json",
    "tools/workbench/install-runtime.mjs",
    "tools/workbench/runtime-layout.mjs",
    "tools/workbench/stage-app.mjs",
    "tools/workbench/builtin-panels.mjs",
    "assembly/packages/data-engine-core/src/main/resources/applications/fixture.json",
    "tools/build-support.mjs",
    "runtime-requirements.txt",
    "launch.sh",
    "LICENSE",
    "NOTICE",
  ]) {
    assert.equal(existsSync(join(ctx, rel)), true, rel);
  }
  for (const path of Object.keys(ownerOperationCatalogs)) {
    assert.deepEqual(readFileSync(join(ctx, "assembly", path)), readFileSync(join(root, path)), path);
  }
});

test("collectMarketBuiltins gathers application market identities and rejects duplicates", async (t) => {
  const root = repo(t, "@ontomato/workbench");
  const applications = join(root, "packages/data-engine-core/src/main/resources/applications");
  writeFileSync(join(applications, "sample.json"), JSON.stringify({
    id: "sample",
    market: {
      id: "example:application:sample",
      handoff: "Use built-in Sample; existing entries continue on /applications/sample.",
    },
  }));
  assert.deepEqual(collectMarketBuiltins(root), {
    builtins: [{
      id: "example:application:sample",
      kind: "application",
      builtinId: "sample",
      handoff: "Use built-in Sample; existing entries continue on /applications/sample.",
    }],
    targetPluginSpi: { identityApiVersion: 1, adapterApiVersion: 1, executionEngineApiVersion: 1 },
    builtinExecutionEngines: ["codex", "pi"],
  });

  const docker = fakeDocker(t, root);
  await withDocker({ ...docker, mode: "ok" }, async () => {
    await buildWorkbenchImage(descriptor(root), ["--arch", "amd64"]);
  });
  const staged = JSON.parse(readFileSync(join(root, ".build/contexts/workbench/amd64/image/market-builtins.json"), "utf8"));
  assert.deepEqual(staged.builtins.map(item => item.id), ["example:application:sample"]);
  assert.deepEqual(staged.targetPluginSpi, { identityApiVersion: 1, adapterApiVersion: 1, executionEngineApiVersion: 1 });
  assert.deepEqual(staged.builtinExecutionEngines, ["codex", "pi"]);

  // Verify extraction follows source changes directly without hardcoded versions.
  writeFileSync(
    join(root, "packages/data-engine-core/src/main/java/io/ontomato/dataengine/identity/spi/IdentityPluginApi.java"),
    "public final class IdentityPluginApi {\n    public static final int VERSION = 3;\n}\n",
  );
  writeFileSync(
    join(root, "packages/data-engine-core/src/main/java/io/ontomato/dataengine/dataAdapter/DataAdapterPluginApi.java"),
    "public final class DataAdapterPluginApi {\n    public static final int VERSION = 5;\n}\n",
  );
  writeFileSync(
    join(root, "packages/contracts/src/execution-engine-plugins.ts"),
    "export const EXECUTION_ENGINE_ADAPTER_API_VERSION = 7 as const;\n",
  );
  assert.deepEqual(collectMarketBuiltins(root).targetPluginSpi, {
    identityApiVersion: 3,
    adapterApiVersion: 5,
    executionEngineApiVersion: 7,
  });

  writeFileSync(join(root, "packages/contracts/src/execution-engine-plugins.ts"), "// missing constant\n");
  assert.throws(() => collectMarketBuiltins(root), /Unable to extract EXECUTION_ENGINE_ADAPTER_API_VERSION/);
  writeFileSync(
    join(root, "packages/contracts/src/execution-engine-plugins.ts"),
    "export const EXECUTION_ENGINE_ADAPTER_API_VERSION = 1 as const;\n",
  );

  writeFileSync(join(applications, "duplicate.json"), JSON.stringify({
    id: "duplicate",
    market: { id: "example:application:sample", handoff: "Duplicate entry." },
  }));
  assert.throws(() => collectMarketBuiltins(root), /Duplicate built-in market identifier/);
});

test("collectMarketBuiltins extracts real repository targetPluginSpi and builtinExecutionEngines matching schema", () => {
  const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  const collected = collectMarketBuiltins(repoRoot);
  assert.deepEqual(collected.targetPluginSpi, {
    identityApiVersion: 1,
    adapterApiVersion: 1,
    executionEngineApiVersion: 1,
  });
  assert.deepEqual(collected.builtinExecutionEngines, [
    "claude-code",
    "codex",
    "dsh",
    "pi",
  ]);
  const tsxLoader = join(repoRoot, "packages/contracts/node_modules/tsx/dist/loader.mjs");
  const script = `
    import { marketBuiltinsFileSchema } from ${JSON.stringify(pathToFileURL(join(repoRoot, "packages/contracts/src/market.ts")).href)};
    const parsed = marketBuiltinsFileSchema.parse(${JSON.stringify(collected)});
    console.log(JSON.stringify(parsed.targetPluginSpi));
  `;
  const stdout = execFileSync(process.execPath, ["--import", tsxLoader, "--input-type=module", "-e", script], {
    cwd: repoRoot,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
  assert.deepEqual(JSON.parse(stdout), collected.targetPluginSpi);
});

test("an early Docker failure rejects without writing output", async (t) => {
  const root = repo(t, "@ontomato/workbench");
  const docker = fakeDocker(t, root);
  await withDocker({ ...docker, mode: "fail-build" }, async () => {
    await assert.rejects(
      () => buildWorkbenchImage(descriptor(root), ["--arch", "arm64"]),
      /docker buildx build failed/,
    );
  });
});

test("a mismatched inspect label or architecture fails build", async (t) => {
  const root = repo(t, "@ontomato/workbench");
  const docker = fakeDocker(t, root);
  await withDocker({ ...docker, mode: "fail-inspect" }, async () => {
    await assert.rejects(
      () => buildWorkbenchImage(descriptor(root), ["--arch", "arm64"]),
      /identity mismatch/,
    );
  });
});

test("stageDirectory keeps repo-relative paths and rejects escapes", () => {
  assert.equal(stageDirectory("apps/workbench"), "apps/workbench");
  assert.equal(stageDirectory("packages/a"), "packages/a");
  assert.throws(() => stageDirectory("../other/apps/workbench"), /outside the stage/);
  assert.throws(() => stageDirectory("../.."), /outside the stage/);
  assert.throws(() => stageDirectory("../../a"), /outside the stage/);
  assert.throws(() => stageDirectory("/app"), /outside the stage/);
  assert.throws(() => stageDirectory("."), /outside the stage/);
});



test("the app launcher fills Python commands only when unset; explicit and empty values pass through", (t) => {
  const launch = fileURLToPath(new URL("../../docker/workbench/launch.sh", import.meta.url));
  const dir = mkdtempSync(join(tmpdir(), "p4-launch-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  writeFileSync(
    join(dir, "node"),
    '#!/bin/sh\nprintf "replay=%s hot=%s\\n" "$ABC_REPLAY_PYTHON_COMMAND" "$HOT_REPORT_PYTHON_COMMAND"\n',
  );
  chmodSync(join(dir, "node"), 0o755);
  const run = (extra) =>
    spawnSync("/bin/sh", [launch], {
      encoding: "utf8",
      env: { PATH: `${dir}:/usr/bin:/bin`, ...extra },
    });
  const cases = [
    [{ ABC_REPLAY_PYTHON_COMMAND: "", HOT_REPORT_PYTHON_COMMAND: "custom-hot" }, "replay= hot=custom-hot\n"],
    [{ ABC_REPLAY_PYTHON_COMMAND: "custom-replay", HOT_REPORT_PYTHON_COMMAND: "custom-hot" }, "replay=custom-replay hot=custom-hot\n"],
  ];
  for (const [extra, expected] of cases) {
    const result = run(extra);
    assert.equal(result.status, 0, JSON.stringify(extra));
    assert.equal(result.stdout, expected, JSON.stringify(extra));
  }
  const unset = run({});
  assert.equal(unset.status, 0);
  assert.match(unset.stdout, /^replay=\S+ hot=\S+\n$/);
});

test("assemble writes own packages, resources, links and web without pairing metadata", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "p4-assemble-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const root = join(dir, "ontoplato");
  const lock = {
    lockfileVersion: "9.0",
    importers: {
      "apps/workbench": {
        dependencies: {
          express: { specifier: "^4.0.0", version: "express@4.22.1" },
          "@ontomato/lib": { specifier: "workspace:*", version: "link:../../packages/app-lib" },
        },
      },
      "packages/app-lib": {
        dependencies: {
          express: { specifier: "^4.0.0", version: "express@4.22.1" },
          "@ontomato/shared": { specifier: "workspace:*", version: "link:../shared" },
        },
        optionalDependencies: { "@probe/native": { specifier: "^1.0.0", version: "@probe/native@1.0.0" } },
      },
      "packages/shared": {
        dependencies: { express: { specifier: "^4.0.0", version: "express@4.22.1" } },
      },
    },
    packages: {
      "express@4.22.1": {
        resolution: { integrity: "sha512-abc" },
        os: ["linux"],
        cpu: ["arm64", "x64"],
      },
      "@probe/native@1.0.0": {
        resolution: { integrity: "sha512-native" },
        os: ["linux"],
        cpu: ["arm64"],
      },
    },
    snapshots: {
      "express@4.22.1": { dependencies: {} },
      "@probe/native@1.0.0": { dependencies: {} },
    },
  };
  const manifests = {
    "apps/workbench": {
      name: "@ontomato/workbench",
      dependencies: { express: "^4.0.0", "@ontomato/lib": "workspace:*" },
    },
    "packages/app-lib": {
      name: "@ontomato/lib",
      type: "module",
      dependencies: { express: "^4.0.0", "@ontomato/shared": "workspace:*" },
      optionalDependencies: { "@probe/native": "^1.0.0" },
    },
    "packages/shared": {
      name: "@ontomato/shared",
      dependencies: { express: "^4.0.0" },
    },
  };
  const members = [];
  const own = (importer, body) => {
    const absolute = join(root, importer);
    mkdirSync(join(absolute, "src"), { recursive: true });
    writeFileSync(join(absolute, "package.json"), `${JSON.stringify(manifests[importer])}\n`);
    writeFileSync(join(absolute, "src/index.ts"), `${body}\n`);
    members.push({ name: manifests[importer].name, path: importer, absolute, manifest: manifests[importer] });
  };
  own("apps/workbench", "workbench");
  own("packages/app-lib", "lib");
  own("packages/shared", "shared");
  writeOwnerOperationCatalogs(root);
  const loader = "packages/app-lib/src/services/product-panels/owner-operation-catalog.ts";
  mkdirSync(dirname(join(root, loader)), { recursive: true });
  copyFileSync(new URL("../../packages/workbench-server/src/services/product-panels/owner-operation-catalog.ts", import.meta.url),
    join(root, loader));
  for (const rel of [
    "packages/shared/skills/SKILL.md",
    "packages/shared/data/knowledge/index.md",
    "packages/app-lib/resources/prompts/system.md",
  ]) {
    mkdirSync(dirname(join(root, rel)), { recursive: true });
    writeFileSync(join(root, rel), "resource\n");
  }
  mkdirSync(join(root, "packages/app-lib/prompts"), { recursive: true });
  writeFileSync(join(root, "packages/app-lib/prompts/keep.md"), "keep\n");
  mkdirSync(join(root, "packages/app-lib/data"), { recursive: true });
  writeFileSync(join(root, "packages/app-lib/data/keep.json"), "{}\n");
  writeFileSync(join(root, "packages/app-lib/data/.env"), "S=E\n");
  mkdirSync(join(root, "dist/web"), { recursive: true });
  writeFileSync(join(root, "dist/web/index.html"), "<html>\n");
  mkdirSync(join(root, "dist/apps-sdk/1.0.0"), { recursive: true });
  writeFileSync(join(root, "dist/apps-sdk/1.0.0/sdk.json"), "{}\n");
  mkdirSync(join(root, "dist/builtin-panels", "catalogue"), { recursive: true });
  writeFileSync(join(root, "dist/builtin-panels", "index.json"), '["catalogue"]\n');
  writeFileSync(join(root, "dist/builtin-panels", "catalogue", "panel.json"), "{}\n");

  const store = root;
  const expressDir = join(store, "node_modules/.pnpm/express@4.22.1/node_modules/express");
  const nativeDir = join(store, "node_modules/.pnpm/@probe+native@1.0.0/node_modules/@probe/native");
  mkdirSync(expressDir, { recursive: true });
  mkdirSync(nativeDir, { recursive: true });

  const linkDep = (pkgDir, name, target) => {
    const dest = join(pkgDir, "node_modules", name);
    mkdirSync(dirname(dest), { recursive: true });
    symlinkSync(target, dest);
  };
  linkDep(join(root, "apps/workbench"), "express", expressDir);
  linkDep(join(root, "packages/app-lib"), "express", expressDir);
  linkDep(join(root, "packages/app-lib"), "@probe/native", nativeDir);
  linkDep(join(root, "packages/shared"), "express", expressDir);

  const record = { appImporter: "apps/workbench", application: "@ontomato/workbench" };
  const selected = members;
  const armStage = join(dir, "stage-arm64");
  assembleAppStage({
    root,
    stageRoot: armStage,
    storeRoot: store,
    record,
    platform: "linux/arm64",
    lock,
    members,
    selected,
  });
  assert.throws(
    () =>
      assembleAppStage({
        root,
        stageRoot: armStage,
        storeRoot: store,
        record,
        platform: null,
        lock,
        members,
        selected,
      }),
    /platform is required/,
  );
  assert.equal(readFileSync(join(armStage, "apps/workbench/src/index.ts"), "utf8"), "workbench\n");
  assert.equal(existsSync(join(armStage, ".image-meta.json")), false);
  assert.equal(existsSync(join(armStage, "dist/web/index.html")), true);
  assert.equal(existsSync(join(armStage, "dist/apps-sdk/1.0.0/sdk.json")), true);
  assert.equal(readFileSync(join(armStage, "dist/builtin-panels/index.json"), "utf8"), '["catalogue"]\n');
  assert.equal(existsSync(join(armStage, "dist/builtin-panels/catalogue/panel.json")), true);
  for (const path of Object.keys(ownerOperationCatalogs)) {
    assert.deepEqual(readFileSync(join(armStage, path)), readFileSync(join(root, path)), path);
  }
  const catalogModule = await import(pathToFileURL(join(armStage, loader)).href);
  assert.deepEqual(catalogModule.ownerOperationCatalog, ownerOperationCatalog);
  assert.equal(
    realpathSync(join(armStage, "apps/workbench/node_modules/express")),
    realpathSync(expressDir),
  );
  assert.equal(
    realpathSync(join(armStage, "packages/app-lib/node_modules/@probe/native")),
    realpathSync(nativeDir),
  );
  assert.equal(
    realpathSync(join(armStage, "apps/workbench/node_modules/@ontomato/lib")),
    realpathSync(join(armStage, "packages/app-lib")),
  );
});

// Synthetic local-build fixtures must not inherit the outer CI build identity.
delete process.env.CI_PIPELINE_ID;
delete process.env.GITHUB_RUN_ID;


test("only formal CI tags select the base SDK version", () => {
  const github = { GITHUB_ACTIONS: "true", GITHUB_WORKFLOW: "Images", GITHUB_REF_TYPE: "tag", GITHUB_REF_NAME: "v4.1.3" };
  const gitlab = { GITLAB_CI: "true", CI_COMMIT_TAG: "v4.1.3" };
  assert.equal(isFormalSdkRelease(github), true);
  assert.equal(isFormalSdkRelease(gitlab), true);
  for (const env of [{}, { PUBLISH_VERSION: "4.1.3" }, { CI_COMMIT_TAG: "v4.1.3" },
    { ...github, GITHUB_REF_TYPE: "branch" }, { ...github, GITHUB_WORKFLOW: "Checks" },
    { ...gitlab, CI_COMMIT_TAG: "" }, { ...gitlab, CI_COMMIT_TAG: "skills-v1.0.0" },
    { ...gitlab, PUBLISH_VERSION: "4.1.3" }]) assert.equal(isFormalSdkRelease(env), false);
});

test("the panel bundle contains the panels referenced by the built-in entry declarations", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "builtin-panel-bundle-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  const owner = join(root, "packages/builtin-panels");
  const panelFolder = join(owner, "ontology/catalogue");
  const javaDirectory = join(root, "packages/data-engine-core/src/main/resources/applications");
  mkdirSync(panelFolder, { recursive: true });
  mkdirSync(javaDirectory, { recursive: true });
  copyFileSync(join(repoRoot, "packages/builtin-panels/index.mjs"), join(owner, "index.mjs"));
  const panelId = "builtin-product-catalogue";
  const registration = { panels: [{ id: panelId }] };
  writeFileSync(join(panelFolder, "registration.json"), JSON.stringify(registration));
  const panelFile = join(panelFolder, "panel.json");
  const entryType = "platform:ApplicationPanelUse";
  const manifest = {
    state: { selectedEntry: { type: { kind: "object", objectType: entryType } } },
    members: {},
  };
  writeFileSync(panelFile, JSON.stringify({ manifest }));
  writeFileSync(join(panelFolder, "panel.html"), '<div id="app"></div>');
  writeFileSync(join(panelFolder, "panel.mjs"), 'import { mountPanel } from "@ontomato/sdk/panel";');
  writeFileSync(join(panelFolder, "recipes.md"), "Open the [capability map](/ontology/assets/capability-map).");
  const projections = [{ id: "builtin-product-catalogue-count", input: { component: "ObjectCount", type: entryType, data: { rows: "count" } } }];
  writeFileSync(join(panelFolder, "projections.json"), JSON.stringify(projections));
  const java = { id: "ontology", declaration: { panelUses: [
    { id: "catalogue", pageKey: "catalogue", path: "/ontology/catalogue", panelId, names: { en: "Catalogue" }, inMenu: false },
  ] } };
  writeFileSync(join(javaDirectory, "ontology.json"), JSON.stringify(java));
  const applications = javaBuiltinApplications(root);
  assert.deepEqual(applications, [java]);

  const options = {
    directory: join(root, "dist/builtin-panels"),
    members: [{ name: "@ontomato/builtin-panels", absolute: owner }],
    applications,
    checks: {
      builtinApplicationPanelUseSchema: { safeParse: () => ({ success: true }) },
      builtinNativeEntrySchema: { safeParse: () => ({ success: true }) },
      builtinProductIdSchema: { safeParse: data => ({ success: true, data }) },
      panelAuthoringManifestSchema: { safeParse: data => ({ success: true, data }) },
    },
    checkSource: checkBuiltinPanelSource,
  };
  await stageBuiltinPanels(options);
  const [relative] = JSON.parse(readFileSync(join(options.directory, "index.json"), "utf8"));
  assert.deepEqual(JSON.parse(readFileSync(join(options.directory, relative, "projections.json"), "utf8")), projections);
  assert.equal(relative, "ontology/catalogue");
  for (const file of ["registration.json", "panel.json", "panel.html", "panel.mjs", "recipes.md"]) {
    assert.equal(readFileSync(join(options.directory, relative, file), "utf8"), readFileSync(join(panelFolder, file), "utf8"));
  }
  const trialAddress = "/applications/app-e2e-capability-map/map";
  for (const [name, source, column] of [
    ["panel.html", `<!-- navigation -->\n<a href="#${trialAddress}">Map</a>`, 11],
    ["panel.mjs", `// Navigation\nnavigate("${trialAddress}");`, 11],
    ["recipes.md", `See below.\r\n[Map](${trialAddress})`, 7],
  ]) {
    const file = join(panelFolder, name);
    const valid = readFileSync(file, "utf8");
    writeFileSync(file, source);
    await assert.rejects(stageBuiltinPanels(options), error =>
      error.message.startsWith(`${file}:2:${column}: `) && error.message.includes("/applications/app-"));
    writeFileSync(file, valid);
  }

  await assert.rejects(stageBuiltinPanels({
    ...options, applications: [...applications, { id: "agents", declaration: {
      panelUses: [{
        id: "teams", pageKey: "teams", path: "/agents/teams", panelId: "builtin-product-teams",
        names: { en: "Teams" }, inMenu: false,
      }],
    } }],
  }), /Built-in application agents, entry teams \(\/agents\/teams\), panel builtin-product-teams: panel is missing from the release/u);
});

test("every shipped builtin panel and application entry passes stageBuiltinPanels with real checks", (t) => {
  const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  const outDir = mkdtempSync(join(tmpdir(), "shipped-builtin-panels-"));
  t.after(() => rmSync(outDir, { recursive: true, force: true }));
  const tsxLoader = join(repoRoot, "packages/contracts/node_modules/tsx/dist/loader.mjs");
  const script = `
    import { existsSync, readdirSync, readFileSync } from "node:fs";
    import { join } from "node:path";
    import * as panelCheck from ${JSON.stringify(pathToFileURL(join(repoRoot, "packages/contracts/src/panel-check.ts")).href)};
    import { checkBuiltinPanelSource } from ${JSON.stringify(pathToFileURL(join(repoRoot, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs")).href)};
    import { javaBuiltinApplications, stageBuiltinPanels } from ${JSON.stringify(pathToFileURL(join(repoRoot, "scripts/workbench/builtin-panels.mjs")).href)};

    const root = ${JSON.stringify(repoRoot)};
    const { platformTypeEntries } = await import(${JSON.stringify(pathToFileURL(join(repoRoot, "packages/workbench-server/src/services/product-panels/type-table.ts")).href)});
    const draftReadOperationIds = [...platformTypeEntries().values()].flatMap(({ operations = [] }) =>
      operations.filter(({ effect, target }) => effect === "read" && target.source === "draft").map(({ id }) => id));
    const packagesDir = join(root, "packages");
    const members = readdirSync(packagesDir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && existsSync(join(packagesDir, entry.name, "package.json")))
      .map((entry) => {
        const absolute = join(packagesDir, entry.name);
        const { name } = JSON.parse(readFileSync(join(absolute, "package.json"), "utf8"));
        return { name, absolute };
      });
    const applications = javaBuiltinApplications(root);
    await stageBuiltinPanels({
      directory: ${JSON.stringify(outDir)},
      members,
      applications,
      checks: { ...panelCheck, draftReadOperationIds },
      checkSource: checkBuiltinPanelSource,
    });
    const index = JSON.parse(readFileSync(join(${JSON.stringify(outDir)}, "index.json"), "utf8"));
    console.log(JSON.stringify({ panels: index.length, applications: applications.length, draftOps: draftReadOperationIds.length }));
  `;
  const stdout = execFileSync(process.execPath, ["--import", tsxLoader, "--input-type=module", "-e", script], {
    cwd: repoRoot,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
  const summary = JSON.parse(stdout);
  assert.ok(summary.panels >= 18, `Expected at least 18 staged builtin panels, got ${summary.panels}`);
  assert.ok(summary.applications >= 1, `Expected built-in applications, got ${summary.applications}`);
  assert.ok(summary.draftOps >= 1, `Expected real draftReadOperationIds, got ${summary.draftOps}`);
});

test("staged builtin-panels.mjs runs from an isolated /tmp/tools/workbench layout outside the workspace", async (t) => {
  const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  const stagedTools = mkdtempSync(join(tmpdir(), "staged-workbench-tools-"));
  const workspaceRoot = mkdtempSync(join(tmpdir(), "staged-workbench-workspace-"));
  t.after(() => {
    rmSync(stagedTools, { recursive: true, force: true });
    rmSync(workspaceRoot, { recursive: true, force: true });
  });

  const toolScript = join(stagedTools, "tools/workbench/builtin-panels.mjs");
  mkdirSync(dirname(toolScript), { recursive: true });
  copyFileSync(join(repoRoot, "scripts/workbench/builtin-panels.mjs"), toolScript);

  const owner = join(workspaceRoot, "packages/builtin-panels");
  const panelFolder = join(owner, "ontology/isolated");
  mkdirSync(panelFolder, { recursive: true });
  copyFileSync(join(repoRoot, "packages/builtin-panels/index.mjs"), join(owner, "index.mjs"));
  writeFileSync(join(panelFolder, "registration.json"), JSON.stringify({ panels: [{ id: "builtin-product-isolated" }] }));
  writeFileSync(join(panelFolder, "panel.json"), JSON.stringify({ manifest: { state: {}, members: {} } }));
  writeFileSync(join(panelFolder, "panel.html"), '<div id="app"></div>');
  writeFileSync(join(panelFolder, "panel.mjs"), 'import { mountPanel } from "@ontomato/sdk/panel";');

  const { stageBuiltinPanels: stagedStageBuiltinPanels } = await import(pathToFileURL(toolScript).href);
  const outDir = join(workspaceRoot, "dist/builtin-panels");
  await stagedStageBuiltinPanels({
    directory: outDir,
    members: [{ name: "@ontomato/builtin-panels", absolute: owner }],
    applications: [],
    checks: {
      builtinApplicationPanelUseSchema: { safeParse: () => ({ success: true }) },
      builtinNativeEntrySchema: { safeParse: () => ({ success: true }) },
      builtinProductIdSchema: { safeParse: data => ({ success: true, data }) },
      panelAuthoringManifestSchema: { safeParse: data => ({ success: true, data }) },
    },
    checkSource: checkBuiltinPanelSource,
  });

  assert.deepEqual(JSON.parse(readFileSync(join(outDir, "index.json"), "utf8")), ["ontology/isolated"]);
});
