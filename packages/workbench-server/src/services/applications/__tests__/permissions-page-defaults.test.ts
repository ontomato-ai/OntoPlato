import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";

type PanelUse = {
  pageKey: string;
  defaultAgent?: { kind: string; agentKind?: string };
};

const REPO_ROOT = path.resolve(__dirname, "../../../../../..");
const PERMISSIONS_APP_FILE = path.join(
  REPO_ROOT,
  "packages/data-engine-core/src/main/resources/applications/permissions.json",
);
const ONTOLOGY_EXTENSION_FILE = path.join(
  REPO_ROOT,
  "packages/data-engine-core/src/main/resources/application-permissions/ontology.json",
);

const EXPECTED_PAGE_KEYS = [
  "permissions-members",
  "permissions-member-detail",
  "permissions-user-attributes",
  "permissions-roles",
  "permissions-role-detail",
  "permissions-policies",
  "permissions-policy-detail",
  "permissions-organization",
];

const EXPECTED_ONTOLOGY_GOVERNANCE_PAGE_KEYS = [
  "ontology-members",
  "ontology-member-detail",
  "ontology-user-attributes",
  "ontology-roles",
  "ontology-role-detail",
  "ontology-policies",
  "ontology-policy-detail",
  "ontology-organization",
];

it("leaves permissions and ontology governance pages without a retired preset defaultAgent or duplicate pageKey", () => {
  const declaration = JSON.parse(readFileSync(PERMISSIONS_APP_FILE, "utf8")) as {
    declaration?: { panelUses?: PanelUse[] };
  };
  const ontologyExtension = JSON.parse(readFileSync(ONTOLOGY_EXTENSION_FILE, "utf8")) as {
    panelUses?: PanelUse[];
  };
  const panelUses = declaration.declaration?.panelUses ?? [];
  const ontologyUses = ontologyExtension.panelUses ?? [];
  const pageKeys = panelUses.map(entry => entry.pageKey);
  const ontologyPageKeys = ontologyUses.map(entry => entry.pageKey);

  expect(panelUses).toHaveLength(EXPECTED_PAGE_KEYS.length);
  expect(pageKeys).toEqual(EXPECTED_PAGE_KEYS);
  expect(ontologyUses).toHaveLength(EXPECTED_ONTOLOGY_GOVERNANCE_PAGE_KEYS.length);
  expect(ontologyPageKeys).toEqual(EXPECTED_ONTOLOGY_GOVERNANCE_PAGE_KEYS);
  expect(new Set([...pageKeys, ...ontologyPageKeys]).size).toBe(pageKeys.length + ontologyPageKeys.length);

  for (const entry of [...panelUses, ...ontologyUses]) {
    expect(entry.defaultAgent, entry.pageKey).toBeUndefined();
  }
});
