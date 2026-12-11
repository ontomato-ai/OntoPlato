import { writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildJavaApp, JAVA_FLAGS, parseJavaArgs } from "../../scripts/data-engine/build-images.mjs";
import { docker, imageCacheArgs } from "../../scripts/build-support.mjs";

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)));
const repoRoot = resolve(appRoot, "../..");
// Proprietary adapters (dm/db2/oracle) ship as external plugins.
const ADAPTER_MODULES = [
  "postgresql",
  "mysql",
  "sqlserver",
  "duckdb",
  "neo4j",
  "elasticsearch",
  "mongodb",
  "clickhouse",
  "arangodb",
  "gaussdb",
  "m3",
];
const adapterTrees = (types) => types.flatMap((type) => [`packages/data-adapters/${type}/pom.xml`, `packages/data-adapters/${type}/src/main`]);
const FLAGS = { ...JAVA_FLAGS };
const HELP =
  "Use make data-engine [ARCH=amd64|arm64] [PROMPT_LANG=zh|en].\nBuilds the final data-engine image, which runs as it is.";

export function describe() {
  return {
    repoRoot,
    component: "data-engine",
    promptLang: "en",
    supportedPromptLangs: ["zh", "en"],
    reactorDir: "ontoplato",
    appModule: "apps/data-engine",
    appLibModules: [
      "packages/data-engine-core",
      ...ADAPTER_MODULES.map((type) => `packages/data-adapters/${type}`),
      "apps/data-engine",
    ],
    excludeArtifactIds: [
      "data-engine-core",
      ...ADAPTER_MODULES.map((type) => `data-adapter-${type}`),
      "data-engine-app",
    ].join(","),
    contextPaths: [
      "pom.xml",
      "mvnw",
      "mvnw.cmd",
      ".mvn",
      "packages/data-engine-core/pom.xml",
      "packages/contracts/src/agent-artifact-markdown-prompt.json",
      "packages/contracts/src/agent-visibility-prompt.json",
      "packages/contracts/src/query-subgraph.schema.json",
      "packages/contracts/src/authoring.java.schema.json",
      "packages/contracts/src/trigger-operation-schemas.json",
      "packages/contracts/src/model-reasoning-levels.json",
      "packages/contracts/src/workbench-management-operations.json",
      "packages/contracts/src/fixed-product-access.json",
      "packages/contracts/src/application-icons.json",
      "packages/contracts/query-subgraph.md",
      "packages/contracts/function-package.md",
      "packages/contracts/examples/query-subgraphs.json",
      "packages/contracts/src/service-logging-format.json",
      "packages/data-engine-core/src/main",
      // Every adapter depends on the shared contract tests in test scope, so Maven resolves it even with tests skipped.
      "packages/data-adapter-test-support/pom.xml",
      "packages/data-adapter-test-support/src/main",
      ...adapterTrees(ADAPTER_MODULES),
      "apps/data-engine/pom.xml",
      "apps/data-engine/src/main",
    ],
    // Maven mirror configuration rides the BuildKit secret only.
    secretExport: {
      mavenSettings: join(homedir(), ".m2", "settings.xml"),
    },
    // Reuse the lifecycle entrypoint directly at the fixed path.
    bin: [
      ["scripts/data-engine/container-entrypoint.sh", "payload/bin/container-entrypoint.sh"],
    ],
    resources: [
      ["packages/data-engine-core/conf-defaults", "payload/conf-defaults"],
      ["packages/contracts/resources/schedule-run-lang", "payload/conf-defaults/schedule-run-lang"],
      ["skills", "payload/skills"],
    ],
    labels: {},
    tagSuffix: "",
  };
}

/**
 * Generate the Buildx bake definition for the Maven export and final image.
 */
export function bakeDefinition(app, { recipe, context, platform, tags, labels, args, reactor }, env = process.env) {
  const { mavenSettings } = app.secretExport;
  const common = { context, platforms: [platform] };
  const exportArgs = { ...reactor };
  if (env.MVNW_REPOURL) exportArgs.MVNW_REPOURL = env.MVNW_REPOURL;
  if (env.GITHUB_REF_TYPE === "tag") exportArgs.ONTOMATO_QUERY_DOCS_TAG = env.GITHUB_REF_NAME;
  return {
    target: {
      export: {
        ...common,
        dockerfile: recipe,
        target: "export",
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

export function bakeCacheOverrides(cache = imageCacheArgs()) {
  const overrides = [];
  for (let i = 0; i < cache.length; i += 2) {
    const flag = cache[i].slice(2);
    // Import registry cache for every bake target (including export) while exporting
    // the maximal cache once from the final image target.
    const target = flag === "cache-from" ? "*" : "image";
    overrides.push("--set", `${target}.${flag}=${cache[i + 1]}`);
  }
  return overrides;
}

function buildDataEngineImage(app, image) {
  const { mavenSettings } = app.secretExport;
  const { recipe, context } = image;
  const definition = bakeDefinition(app, image);
  const file = join(dirname(context), "docker-bake.json");
  writeFileSync(file, JSON.stringify(definition));
  const overrides = bakeCacheOverrides();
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
  await buildJavaApp(app, invocation, (image) => buildDataEngineImage(app, image));
}

if (process.argv[1] === fileURLToPath(import.meta.url))
  main(process.argv.slice(2)).catch((error) => {
    console.error(`[build] ${error.message}`);
    process.exitCode = 1;
  });
