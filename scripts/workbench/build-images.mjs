// Host builder for the workbench final image.
import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  buildStamp,
  docker,
  imageBuildArgs,
  imageLabels,
  imageCacheArgs,
  inspectImage,
  parseOptions,
  readRevision,
  sourceIdentity,
  stagingDirectory,
} from "../build-support.mjs";
import { collectMetadataContext, copyWorkspaceWithInstallMetadata } from "../pnpm-workspace-context.mjs";
import { writeMarketBuiltins } from "./market-builtins.mjs";
import { copyOwnerOperationCatalogs } from "./stage-app.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const SCRIPTS = dirname(HERE);
const FLAGS = { "--arch": "value" };
const GEWU_MODELING_SDK_ENTRY = "applications/data-governance/component-package/modeling/builtin/build-sdk-entry.mjs";
const GEWU_MODELING_SDK_OUTPUT = "packages/apps-sdk/src/generated/gewu-modeling.js";

const TOOLS = [
  "apt-install.sh",
  "workbench/install-runtime.mjs",
  "workbench/runtime-layout.mjs",
  "workbench/production-graph.mjs",
  "workbench/stage-app.mjs",
  "workbench/builtin-panels.mjs",
  "build-support.mjs",
  "third_party_notices.py",
];

function baseBuild(arch) {
  return ["buildx", "build", "--provenance=false", "--platform", `linux/${arch}`];
}

function copyLicenses(repoRoot, context) {
  for (const name of ["LICENSE", "NOTICE"]) {
    cpSync(join(repoRoot, name), join(context, name));
  }
}

function resolveSkillsRoot(repoRoot) {
  const skills = join(repoRoot, "skills");
  if (existsSync(skills)) return skills;
  throw new Error(`Skills directory not found at ${skills}`);
}

function buildGeWuModelingSdk(repoRoot) {
  const entry = join(repoRoot, GEWU_MODELING_SDK_ENTRY);
  if (!existsSync(entry)) throw new Error(`GeWu modeling SDK entry not found at ${entry}`);
  execFileSync(process.execPath, [entry], { cwd: repoRoot, stdio: "inherit" });
}

function stageGeWuModelingSdk(repoRoot, context) {
  const source = join(repoRoot, GEWU_MODELING_SDK_OUTPUT);
  if (!existsSync(source)) throw new Error(`Generated GeWu modeling SDK not found at ${source}`);
  const destination = join(context, "workspace", GEWU_MODELING_SDK_OUTPUT);
  mkdirSync(dirname(destination), { recursive: true });
  cpSync(source, destination);
  for (const file of ["gewu-data-sync.js", "GewuDataSync.vue"]) {
    cpSync(join(dirname(source), file), join(dirname(destination), file));
  }
}

async function copyTools(repoRoot, context) {
  for (const rel of TOOLS) cpSync(join(SCRIPTS, rel), join(context, "tools", rel));
  cpSync(join(repoRoot, "docker/workbench/launch.sh"), join(context, "launch.sh"));
  // Module guards verify staged tools load without running main.
  await import(pathToFileURL(join(context, "tools/workbench/install-runtime.mjs")).href);
  await import(pathToFileURL(join(context, "tools/workbench/stage-app.mjs")).href);
  await import(pathToFileURL(join(context, "tools/workbench/builtin-panels.mjs")).href);
}

function assertWorkbenchImage(tag, arch, component, version) {
  const inspected = inspectImage(tag, `linux/${arch}`);
  const labels = inspected && inspected.Config && inspected.Config.Labels ? inspected.Config.Labels : {};
  if (
    !inspected ||
    inspected.Os !== "linux" ||
    inspected.Architecture !== arch ||
    labels["io.ontomato.component"] !== component ||
    labels["org.opencontainers.image.version"] !== version
  )
    throw new Error(`Built image identity mismatch: ${tag}`);
}

export function isFormalSdkRelease(env) {
  if (env.PUBLISH_VERSION) return false;
  return (env.GITHUB_ACTIONS === "true" && env.GITHUB_WORKFLOW === "Images"
    && env.GITHUB_REF_TYPE === "tag" && /^v\d/.test(env.GITHUB_REF_NAME ?? ""))
    || (env.GITLAB_CI === "true" && /^v\d/.test(env.CI_COMMIT_TAG ?? ""));
}

export async function buildWorkbenchImage(app, args) {
  if (args.includes("--help") || args.includes("-h")) {
    console.log("Use node apps/workbench/build.mjs --arch amd64|arm64");
    return;
  }
  const parsed = parseOptions(args, FLAGS);
  const arch = parsed["--arch"];
  const version = readRevision(readFileSync(join(app.repoRoot, "pom.xml"), "utf8"));
  const source = sourceIdentity(app.repoRoot);
  const stamp = buildStamp(version, source);
  buildGeWuModelingSdk(app.repoRoot);
  const tag = `${app.component}:${stamp}-${arch}`;
  const alias = `${app.component}:deploy-${arch}`;

  const context = stagingDirectory(app.repoRoot, "workbench", arch, "image");
  const record = collectMetadataContext({
    root: app.repoRoot,
    appImporter: app.appImporter,
    destination: context,
  });
  writeFileSync(join(context, "build-info.json"), `${JSON.stringify({
    version: stamp,
    sources: [{ id: "ontoplato", revision: source.revision }],
  })}\n`);
  writeMarketBuiltins(app.repoRoot, join(context, "market-builtins.json"));
  copyWorkspaceWithInstallMetadata(app.repoRoot, context, record);
  stageGeWuModelingSdk(app.repoRoot, context);
  // Only ship build inputs. Local credentials and installations stay on the build host.
  for (const file of ["package.json", "package-lock.json", "tsconfig.json", "tsconfig.build.json", "src", "migrations"]) {
    cpSync(join(app.repoRoot, "services/taxis/backend", file), join(context, "taxis", file), { recursive: true });
  }
  for (const file of ["operations.json", "views.json"]) {
    const source = join("services/taxis/opc", file);
    cpSync(join(app.repoRoot, source), join(context, "workspace", source));
  }
  const assembly = join(context, "assembly");
  cpSync(resolveSkillsRoot(app.repoRoot), join(assembly, "skills"), { recursive: true });
  const applications = "packages/data-engine-core/src/main/resources/applications";
  cpSync(join(app.repoRoot, applications), join(assembly, applications), { recursive: true });
  copyOwnerOperationCatalogs(app.repoRoot, assembly);
  await copyTools(app.repoRoot, context);
  copyLicenses(app.repoRoot, context);
  writeFileSync(
    join(context, "runtime-requirements.txt"),
    readFileSync(join(app.repoRoot, "docker/workbench/requirements.txt")),
  );

  const dockerfile = join(app.repoRoot, "docker/workbench/Dockerfile");
  console.log(`[build] workbench ${tag}`);
  docker([
    ...baseBuild(arch),
    ...imageCacheArgs(),
    ...imageBuildArgs(),
    "--load",
    "--build-arg",
    `APPLICATION=${record.application}`,
    "--build-arg",
    `TARGETPLATFORM=linux/${arch}`,
    // Only formal CI tag builds ship the base SDK version. All other builds use output content.
    "--build-arg",
    `APPS_SDK_BUILD=${JSON.stringify({
      release: isFormalSdkRelease(process.env),
      product: "ontoplato",
    })}`,
    ...imageLabels(app.component, version, stamp),
    "-t",
    tag,
    "-t",
    alias,
    "-f",
    dockerfile,
    context,
  ]);
  assertWorkbenchImage(tag, arch, app.component, version);
}
