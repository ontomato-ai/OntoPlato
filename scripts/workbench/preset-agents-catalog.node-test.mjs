import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  PRESET_AGENTS_CATALOG_PATH,
  PRESET_AGENTS_CATALOG_RELATIVE_PATH,
} from "./generate-preset-agents-catalog.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "../..");
const TSX_LOADER = join(REPO_ROOT, "packages/contracts/node_modules/tsx/dist/loader.mjs");
const GENERATOR_SCRIPT = join(HERE, "generate-preset-agents-catalog.mjs");

function runGenerator(args = []) {
  return execFileSync(process.execPath, ["--import", pathToFileURL(TSX_LOADER).href, GENERATOR_SCRIPT, ...args], {
    cwd: REPO_ROOT,
    encoding: "utf8",
  });
}

test("preset-agents.generated.json matches preset-definitions.ts byte-for-byte", () => {
  assert.equal(
    existsSync(PRESET_AGENTS_CATALOG_PATH),
    true,
    `Expected generated catalog at ${PRESET_AGENTS_CATALOG_RELATIVE_PATH}`,
  );
  const onDisk = readFileSync(PRESET_AGENTS_CATALOG_PATH, "utf8");
  const freshlyGenerated = runGenerator(["--stdout"]);
  assert.equal(
    onDisk,
    freshlyGenerated,
    `Catalog drift detected in ${PRESET_AGENTS_CATALOG_RELATIVE_PATH}; run 'pnpm build:preset-agents'`,
  );
  assert.doesNotThrow(() => runGenerator(["--check"]));
});

test("preset-agents.generated.json contains the shipped platform presets with unique kinds", () => {
  const catalog = JSON.parse(readFileSync(PRESET_AGENTS_CATALOG_PATH, "utf8"));
  assert.equal(catalog.schemaVersion, 1);
  assert.ok(Array.isArray(catalog.presets) && catalog.presets.length >= 7);
  const kinds = catalog.presets.map((item) => item.kind);
  assert.equal(new Set(kinds).size, kinds.length);
  for (const required of ["regular", "analysis", "knowledge-governance", "app-builder", "ops-diagnosis", "retrieval"]) {
    assert.ok(kinds.includes(required), `Missing required preset kind '${required}'`);
  }
  const retrieval = catalog.presets.find((item) => item.kind === "retrieval");
  assert.equal(retrieval.id, "dd3b91b9-9214-4aa6-9937-fb07fd37b232");
  assert.equal(retrieval.applicationId, null);
  assert.deepEqual(retrieval.definition.skills, []);
  assert.equal(retrieval.builtInSkills.length, 2);
});

test("gewu-modeling preloads the original modeling method and its platform tool bindings together", () => {
  const catalog = JSON.parse(readFileSync(PRESET_AGENTS_CATALOG_PATH, "utf8"));
  const gewu = catalog.presets.find((item) => item.kind === "gewu-modeling");
  assert.ok(gewu, "Missing gewu-modeling preset");
  const method = (gewu.builtInSkills ?? []).find(
    (skill) => skill.namespace?.kind === "provider" && skill.namespace?.provider === "platform"
      && skill.name === "gewu-ontology-modeling",
  );
  assert.ok(method, "gewu-modeling should expose the ontology modeling method skill");
  assert.equal(method.preload, true);
  assert.equal(
    (gewu.builtInSkills ?? []).some((skill) => skill.name === "ontoplato-gewu-modeling" && skill.preload === true),
    true,
  );
  assert.equal(
    (gewu.builtInSkills ?? []).some((skill) => skill.name === "ontoplato-gewu-questions"),
    true,
  );
  assert.equal(
    (gewu.builtInSkills ?? []).some((skill) => skill.name === "ontoplato-gewu-semantics"),
    true,
  );
  assert.equal(
    (gewu.builtInSkills ?? []).some((skill) => skill.name === "ontoplato-gewu-quality"),
    true,
  );
  assert.equal(
    (gewu.builtInSkills ?? []).some((skill) => skill.name === "ontoplato-gewu-extraction"),
    true,
  );
  assert.equal(
    (gewu.builtInSkills ?? []).some((skill) => skill.name === "ontoplato-gewu-import" && skill.preload === true),
    true,
  );
});

test("gewu-knowledge is a dedicated interview preset with the native knowledge method and commands", () => {
  const catalog = JSON.parse(readFileSync(PRESET_AGENTS_CATALOG_PATH, "utf8"));
  const knowledge = catalog.presets.find((item) => item.kind === "gewu-knowledge");
  assert.ok(knowledge, "Missing gewu-knowledge preset");
  assert.equal(knowledge.applicationId, "app-datagov-workbench");
  const skills = knowledge.builtInSkills ?? [];
  assert.equal(skills.some((skill) => skill.name === "ontoplato-gewu-knowledge" && skill.preload === true), true);
  assert.equal(skills.some((skill) => skill.name === "ontoplato-gewu-modeling" && skill.preload === true), true);
  assert.equal(skills.some((skill) => skill.name === "ontoplato-gewu-questions" && skill.preload === true), true);
  assert.equal(skills.some((skill) => skill.name === "ontoplato-gewu-extraction" && skill.preload === true), true);
  assert.equal(skills.some((skill) => skill.name === "gewu-ontology-modeling"), false);
  assert.ok((knowledge.supportedCallbacks ?? []).includes("page-control"));
});
