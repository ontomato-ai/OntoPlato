import { writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildJavaApp, JAVA_FLAGS, parseJavaArgs } from "../../../ontomato/scripts/data-engine/build-images.mjs";
import { app as publicApp, PUBLIC_ADAPTER_MODULES } from "../../../ontomato/apps/data-engine/build.mjs";

import { docker, imageCacheArgs } from "../../../ontomato/scripts/build-support.mjs";

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)));
const repoRoot = resolve(appRoot, "../..");
const publicRoot = resolve(repoRoot, "../ontomato");
// Data adapter modules of both reactors; the enterprise app installs all of them.
const ENTERPRISE_ADAPTERS = ["m3", "dm", "oracle", "db2"];
// 企业独有技能目录（公共技能目录从公共仓 build.mjs 单源复用，此处仅追加企业自有项）。
const ENTERPRISE_SKILLS = [];
const adapterTrees = (types) => types.flatMap((type) => [`packages/data-adapters/${type}/pom.xml`, `packages/data-adapters/${type}/src/main`]);
const FLAGS = { ...JAVA_FLAGS };
const HELP =
  "Use make data-engine [ARCH=amd64|arm64] [PROMPT_LANG=zh|en].\nBuilds the final datarag image, which runs as it is.";

/**
 * 从公共仓 data-engine 构建描述中读取公共技能目录清单，保证公共技能清单只有一处归属。
 */
export function publicSkillPaths(sourceApp = publicApp) {
  const tree = sourceApp.contextTrees.find((entry) => entry.dest === "ontomato");
  if (!tree) {
    throw new Error("公共仓 apps/data-engine/build.mjs 缺少 ontomato 上下文树");
  }
  return tree.paths.filter((entry) => entry.startsWith("agent-skills/"));
}

export function describe({ publicApp: publicSource = publicApp, enterpriseSkills = ENTERPRISE_SKILLS } = {}) {
  return {
    repoRoot,
    versionPom: resolve(publicRoot, "pom.xml"),
    sources: [
      { id: "ontomato", root: publicRoot },
      { id: "enterprise", root: repoRoot },
    ],
    component: "datarag",
    promptLang: "zh",
    supportedPromptLangs: ["zh", "en"],
    reactorDir: "enterprise",
    appModule: "apps/data-engine",
    appLibModules: [
      "../ontomato/packages/data-engine-core",
      ...PUBLIC_ADAPTER_MODULES.map((type) => `../ontomato/packages/data-adapters/${type}`),
      ...ENTERPRISE_ADAPTERS.map((type) => `packages/data-adapters/${type}`),
      "packages/data-engine-enterprise",
      "apps/data-engine",
    ],
    excludeArtifactIds: [
      "data-engine-core",
      ...[...PUBLIC_ADAPTER_MODULES, ...ENTERPRISE_ADAPTERS].map((type) => `data-adapter-${type}`),
      "data-engine-enterprise",
      "data-engine-enterprise-app",
    ].join(","),
    contextTrees: [
      {
        dest: "ontomato",
        root: publicRoot,
        paths: [
          "pom.xml",
          "mvnw",
          "mvnw.cmd",
          ".mvn",
          "packages/data-engine-core/pom.xml",
          ...publicSkillPaths(publicSource),
          "packages/contracts/src/agent-artifact-markdown-prompt.json",
          "packages/contracts/src/agent-visibility-prompt.json",
          "packages/contracts/src/query-subgraph.schema.json",
          "packages/contracts/src/authoring.java.schema.json",
          "packages/contracts/src/model-reasoning-levels.json",
          "packages/contracts/src/workbench-management-operations.json",
          "packages/contracts/src/fixed-product-access.json",
          "packages/contracts/query-subgraph.md",
          "packages/contracts/function-package.md",
          "packages/contracts/examples/query-subgraphs.json",
          "packages/contracts/src/service-logging-format.json",
          "packages/data-engine-core/src/main",
          // Every adapter depends on the shared contract tests in test scope, so Maven resolves it even with tests skipped.
          "packages/data-adapter-test-support/pom.xml",
          "packages/data-adapter-test-support/src/main",
          ...adapterTrees(PUBLIC_ADAPTER_MODULES),
        ],
      },
      {
        dest: "enterprise",
        root: repoRoot,
        paths: [
          "pom.xml",
          ...adapterTrees(ENTERPRISE_ADAPTERS),
          "packages/data-engine-enterprise/pom.xml",
          "packages/data-engine-enterprise/src/main",
          "apps/data-engine/pom.xml",
          "apps/data-engine/src/main",
          ...enterpriseSkills,
        ],
      },
    ],
    // Maven mirror configuration rides the BuildKit secret only.
    secretExport: {
      mavenSettings: join(homedir(), ".m2", "settings.xml"),
    },
    // Reuse the public lifecycle entrypoint directly at the fixed path.
    bin: [
      [publicRoot, "scripts/data-engine/container-entrypoint.sh", "payload/bin/container-entrypoint.sh"],
    ],
    // Public English defaults first, then the enterprise edition files over them.
    resources: [
      ...publicSource.resources,
      [repoRoot, "packages/data-engine-enterprise/conf-defaults", "payload/conf-defaults"],
      [repoRoot, "packages/brand-enterprise/resources/schedule-run-lang", "payload/conf-defaults/schedule-run-lang"],
    ],
    labels: {},
    tagSuffix: "",
  };
}

/**
 * 生成 Buildx bake 配置；当调用方提供 MVNW_REPOURL 时透传给 export 阶段，与公共镜像构建保持同一 Maven Wrapper 下载源。
 */
export function bakeDefinition(app, { recipe, context, platform, tags, labels, args, reactor }, env = process.env) {
  const { mavenSettings } = app.secretExport;
  const common = { context, platforms: [platform] };
  const exportArgs = { ...reactor };
  if (env.MVNW_REPOURL) exportArgs.MVNW_REPOURL = env.MVNW_REPOURL;
  return {
    target: {
      recipe: { ...common, dockerfile: recipe, target: "recipe" },
      export: {
        ...common,
        dockerfile: join(repoRoot, "docker/data-engine/Dockerfile"),
        contexts: { "java-recipe": "target:recipe" },
        secret: [`id=maven-settings,src=${mavenSettings}`],
        args: exportArgs,
      },
      image: {
        ...common,
        dockerfile: recipe,
        target: "image",
        contexts: { exported: "target:export" },
        args,
        tags,
        labels,
        attest: ["type=provenance,disabled=true"],
      },
    },
  };
}

function buildEnterpriseImage(app, image) {
  const { mavenSettings } = app.secretExport;
  const { recipe, context } = image;
  const definition = bakeDefinition(app, image);
  const file = join(dirname(context), "docker-bake.json");
  writeFileSync(file, JSON.stringify(definition));
  const cache = imageCacheArgs();
  const overrides = [];
  for (let i = 0; i < cache.length; i += 2) {
    overrides.push("--set", `image.${cache[i].slice(2)}=${cache[i + 1]}`);
  }
  docker([
    "buildx", "bake", "-f", file, "--load",
    `--allow=fs.read=${recipe}`,
    `--allow=fs.read=${mavenSettings}`,
    ...overrides,
    "image",
  ]);
}

async function main(args) {
  const invocation = parseJavaArgs(args, FLAGS);
  if (invocation.help) {
    console.log(HELP);
    return;
  }
  const app = describe(invocation);
  await buildJavaApp(app, invocation, (image) => buildEnterpriseImage(app, image));
}

if (process.argv[1] === fileURLToPath(import.meta.url))
  main(process.argv.slice(2)).catch((error) => {
    console.error(`[build] ${error.message}`);
    process.exitCode = 1;
  });
