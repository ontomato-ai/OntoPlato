import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "node:test";
import { readAdapterApiVersion } from "../../scripts/data-engine/build-images.mjs";
import { bakeCacheOverrides, bakeDefinition, describe } from "./build.mjs";

const buildOptions = { "--arch": "amd64" };

test("data-engine image builder reads DataAdapterPluginApi.VERSION from single source of truth", () => {
  const version = readAdapterApiVersion();
  assert.match(version, /^[1-9]\d*$/);
});

function pomResources(pomXml, targetPrefix) {
  const resources = [];
  for (const [resource] of pomXml.matchAll(/<resource>[\s\S]*?<\/resource>/g)) {
    const targetPath = /<targetPath>([^<]+)<\/targetPath>/.exec(resource)?.[1];
    if (!targetPath?.startsWith(targetPrefix)) continue;
    const directory = /<directory>([^<]+)<\/directory>/.exec(resource)?.[1];
    const includes = [...resource.matchAll(/<include>([^<]+)<\/include>/g)].map(([, item]) => item);
    resources.push({ directory, targetPath, includes });
  }
  return resources;
}

function assertStagedFromSource(source, paths, kind) {
  assert.ok(paths.length > 0);
  for (const target of paths) {
    assert.ok(existsSync(target), `Missing source ${kind}: ${target}`);
    assert.ok(source.paths.some((path) => {
      const staged = resolve(source.root, path);
      return target === staged || target.startsWith(staged + "/");
    }), `${kind} omitted from enterprise build context: ${target}`);
  }
}

// Inspect the staging declaration without invoking Maven or Docker.
test("data-engine staging includes every ontology contract resource declared by the core POM", () => {
  const app = describe({ parsed: buildOptions });
  const source = app.contextTrees.find((tree) => tree.dest === "ontoplato");
  const pom = readFileSync(resolve(source.root, "packages/data-engine-core/pom.xml"), "utf8");
  const contracts = [];
  for (const { directory, includes } of pomResources(pom, "ontology-contracts")) {
    assert.ok(directory?.startsWith("../contracts"), `Unexpected contract resource directory: ${directory}`);
    for (const include of includes)
      contracts.push(resolve(source.root, "packages/data-engine-core", directory, include));
  }
  assertStagedFromSource(source, contracts, "contract");
});

test("data-engine staging includes unified payload/skills and POM omits classpath ontology-skills", () => {
  const app = describe({ parsed: buildOptions });
  const source = app.contextTrees.find((tree) => tree.dest === "ontoplato");
  const pom = readFileSync(resolve(source.root, "packages/data-engine-core/pom.xml"), "utf8");
  assert.deepEqual(pomResources(pom, "ontology-skills"), []);
  const skillsResource = app.resources.find(([, src, dest]) => src === "skills" && dest === "payload/skills");
  assert.ok(skillsResource, "Data-engine resources must include unified payload/skills");
  assert.equal(skillsResource[0], app.repoRoot);
  assert.ok(existsSync(resolve(skillsResource[0], skillsResource[1])), "Unified skills directory must exist at repository root");
});

test("data-engine bake definition forwards MVNW_REPOURL to the export stage when set", () => {
  const app = describe({ parsed: buildOptions });
  const image = {
    recipe: "/tmp/recipe.Dockerfile",
    context: "/tmp/context",
    platform: "linux/amd64",
    tags: ["datarag:deploy-amd64"],
    labels: {},
    args: { ONTOMATO_PRODUCT_VERSION: "5.0.0", ONTOMATO_PRODUCT_BUILD: "5.0.0" },
    reactor: { REACTOR_DIR: "ontoplato", APP_MODULE: "apps/data-engine" },
  };
  const withRepoUrl = bakeDefinition(app, image, { MVNW_REPOURL: "https://repository.apache.org/content/repositories/releases" });
  assert.equal(withRepoUrl.target.export.args.MVNW_REPOURL, "https://repository.apache.org/content/repositories/releases");

  const withoutRepoUrl = bakeDefinition(app, image, {});
  assert.equal("MVNW_REPOURL" in withoutRepoUrl.target.export.args, false);
});

test("data-engine bake cache imports for every target and exports once from image", () => {
  const ref = "ghcr.io/ontomato-ai/ontoplato-build-cache:data-engine-amd64";
  assert.deepEqual(bakeCacheOverrides([]), []);
  assert.deepEqual(
    bakeCacheOverrides([
      "--cache-from", `type=registry,ref=${ref}`,
      "--cache-to", `type=registry,ref=${ref},mode=max`,
    ]),
    [
      "--set", `*.cache-from=type=registry,ref=${ref}`,
      "--set", `image.cache-to=type=registry,ref=${ref},mode=max`,
    ],
  );
  assert.deepEqual(
    bakeCacheOverrides(["--cache-from", `type=registry,ref=${ref}`]),
    ["--set", `*.cache-from=type=registry,ref=${ref}`],
  );
});
