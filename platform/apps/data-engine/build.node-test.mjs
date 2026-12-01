import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "node:test";
import { app as publicApp } from "../../../ontomato/apps/data-engine/build.mjs";
import { bakeDefinition, describe, publicSkillPaths } from "./build.mjs";

const buildOptions = { "--arch": "amd64" };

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
test("enterprise staging includes every ontology contract resource declared by the public POM", () => {
  const app = describe({ parsed: buildOptions });
  const source = app.contextTrees.find((tree) => tree.dest === "ontomato");
  const pom = readFileSync(resolve(source.root, "packages/data-engine-core/pom.xml"), "utf8");
  const contracts = [];
  for (const { directory, includes } of pomResources(pom, "ontology-contracts")) {
    assert.ok(directory?.startsWith("../contracts"), `Unexpected contract resource directory: ${directory}`);
    for (const include of includes)
      contracts.push(resolve(source.root, "packages/data-engine-core", directory, include));
  }
  assertStagedFromSource(source, contracts, "contract");
});

test("enterprise staging includes every ontology skill resource declared by the public POM", () => {
  const app = describe({ parsed: buildOptions });
  const source = app.contextTrees.find((tree) => tree.dest === "ontomato");
  const pom = readFileSync(resolve(source.root, "packages/data-engine-core/pom.xml"), "utf8");
  const skills = pomResources(pom, "ontology-skills").map(({ directory }) => {
    assert.ok(directory?.startsWith("../../agent-skills/"), `Unexpected skill resource directory: ${directory}`);
    return resolve(source.root, "packages/data-engine-core", directory);
  });
  assertStagedFromSource(source, skills, "skill");
});

test("enterprise staging reuses the public skill list and tracks additions, removals, and enterprise additions", () => {
  const baselinePublicSkills = publicSkillPaths(publicApp);
  assert.ok(baselinePublicSkills.length > 0);

  const baselineApp = describe({ parsed: buildOptions });
  const baselineOntomato = baselineApp.contextTrees.find((tree) => tree.dest === "ontomato");
  assert.deepEqual(
    baselineOntomato.paths.filter((entry) => entry.startsWith("agent-skills/")),
    baselinePublicSkills,
  );

  const addedSkill = "agent-skills/synthetic-new-skill";
  const extendedPublicApp = {
    ...publicApp,
    contextTrees: publicApp.contextTrees.map((tree) =>
      tree.dest === "ontomato" ? { ...tree, paths: [...tree.paths, addedSkill] } : tree,
    ),
  };
  const extendedOntomato = describe({ parsed: buildOptions, publicApp: extendedPublicApp })
    .contextTrees.find((tree) => tree.dest === "ontomato");
  assert.ok(extendedOntomato.paths.includes(addedSkill));

  const removedSkill = baselinePublicSkills[0];
  const reducedPublicApp = {
    ...publicApp,
    contextTrees: publicApp.contextTrees.map((tree) =>
      tree.dest === "ontomato"
        ? { ...tree, paths: tree.paths.filter((entry) => entry !== removedSkill) }
        : tree,
    ),
  };
  const reducedOntomato = describe({ parsed: buildOptions, publicApp: reducedPublicApp })
    .contextTrees.find((tree) => tree.dest === "ontomato");
  assert.equal(reducedOntomato.paths.includes(removedSkill), false);
  assert.deepEqual(
    reducedOntomato.paths.filter((entry) => entry.startsWith("agent-skills/")),
    baselinePublicSkills.slice(1),
  );

  const enterpriseSkill = "agent-skills/enterprise-only-skill";
  const withEnterpriseSkill = describe({
    parsed: buildOptions,
    enterpriseSkills: [enterpriseSkill],
  });
  const enterpriseTree = withEnterpriseSkill.contextTrees.find((tree) => tree.dest === "enterprise");
  assert.ok(enterpriseTree.paths.includes(enterpriseSkill));
  assert.equal(
    withEnterpriseSkill.contextTrees.find((tree) => tree.dest === "ontomato").paths.includes(enterpriseSkill),
    false,
  );
});

test("enterprise bake definition forwards MVNW_REPOURL to the export stage when set", () => {
  const app = describe({ parsed: buildOptions });
  const image = {
    recipe: "/tmp/recipe.Dockerfile",
    context: "/tmp/context",
    platform: "linux/amd64",
    tags: ["datarag:deploy-amd64"],
    labels: {},
    args: { ONTOMATO_PRODUCT_VERSION: "5.0.0", ONTOMATO_PRODUCT_BUILD: "5.0.0" },
    reactor: { REACTOR_DIR: "enterprise", APP_MODULE: "apps/data-engine" },
  };
  const withRepoUrl = bakeDefinition(app, image, { MVNW_REPOURL: "https://repository.apache.org/content/repositories/releases" });
  assert.equal(withRepoUrl.target.export.args.MVNW_REPOURL, "https://repository.apache.org/content/repositories/releases");

  const withoutRepoUrl = bakeDefinition(app, image, {});
  assert.equal("MVNW_REPOURL" in withoutRepoUrl.target.export.args, false);
});
