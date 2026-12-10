import { readFileSync } from "node:fs";
import { mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { describe, expect, it, vi } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { builtinApplicationSchema } from "@ontomato/contracts/platform-identity";
import { DELETE_PERMISSION_ATTRIBUTE, PERMISSION_ATTRIBUTE } from "@ontomato/contracts/platform-object-types";

const repoRoot = resolve(__dirname, "../../../../../..");
const panelDir = builtinPanelDir("governance-user-attributes");
const resources = resolve(repoRoot, "packages/data-engine-core/src/main/resources");
const REQUIRED_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"] as const;

vi.mock(
  "../../app-builder/sdk",
  async () => {
    const { components } = await import(resolve(repoRoot, "packages/apps-sdk/src/catalogue.ts"));
    return {
      readCurrentAppSdkComponents: async () => ({
        version: "1.5.2",
        digest: "0".repeat(64),
        catalogue: {
          version: "1.5.2",
          components: components.map((component: Record<string, unknown>) => ({
            ...component,
            ports: { props: [], slots: [], events: [] },
          })),
        },
      }),
    };
  },
);

describe("governance-user-attributes built-in panel contract & packaging", () => {
  it("passes the built-in panel check and loader, and sits after Members in both governance entries", async () => {
    const { checkBuiltinPanelSource } = await import(
      resolve(repoRoot, "skills/en/ontoplato-app-builder/scripts/panel-check.mjs")
    );
    const { platformTypeEntries } = await import(
      resolve(repoRoot, "packages/workbench-server/src/services/product-panels/type-table.ts")
    );
    const { readBuiltinProducts } = await import(
      resolve(repoRoot, "packages/workbench-server/src/services/product-panels/builtin-products.ts")
    );

    const typeMap = platformTypeEntries();
    const entry = typeMap.get(PERMISSION_ATTRIBUTE);
    expect(Object.keys(entry?.reads ?? {})).toEqual(expect.arrayContaining(["query", "record", "form", "createForm"]));
    expect(entry?.operations?.map((op: { id: string }) => op.id)).toEqual([`${PERMISSION_ATTRIBUTE}.save`, DELETE_PERMISSION_ATTRIBUTE]);
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations
        .filter((operation: { effect: string; target: { source: string } }) =>
          operation.effect === "read" && operation.target.source === "draft")
        .map((operation: { id: string }) => operation.id),
    );
    const check = await checkBuiltinPanelSource(panelDir, { ...panelCheck, draftReadOperationIds });
    expect(check.panelId).toBe("builtin-product-governance-user-attributes");

    const desc = JSON.parse(readFileSync(resolve(panelDir, "panel.json"), "utf8"));
    expect(Object.keys(desc.manifest.members).sort()).toEqual(["attributesList", "createAttributeForm", "editAttributeForm"]);
    expect(desc.manifest.members.attributesList.operations.deleteAttribute)
      .toEqual({ operation: DELETE_PERMISSION_ATTRIBUTE, target: "row" });
    expect(desc.manifest.members.attributesList.config.columns.map((c: { key: string }) => c.key))
      .toEqual(["attrName", "className", "matchField", "accountField", "match", "valueField"]);
    // The page says what it is for next to the other two kinds of user values.
    expect(readFileSync(resolve(panelDir, "panel.html"), "utf8")).toContain("t('attributes.hint')");
    for (const locale of REQUIRED_LOCALES) expect(desc.content.messages[locale]["attributes.hint"]).toBeTruthy();

    const bundle = await mkdtemp(resolve(tmpdir(), "governance-user-attributes-builtin-"));
    try {
      await symlink(panelDir, resolve(bundle, "governance-user-attributes"));
      await writeFile(resolve(bundle, "index.json"), JSON.stringify(["governance-user-attributes"]));
      const { panels, projections } = await readBuiltinProducts(bundle);
      expect(panels.has("builtin-product-governance-user-attributes")).toBe(true);
      expect(projections.get("builtin-product-5e7a2c41-8d3f-4b6a-9c12-600000000001")?.operations?.deleteAttribute)
        .toMatchObject({ operation: { kind: "PlatformOperation", id: DELETE_PERMISSION_ATTRIBUTE }, target: { row: true } });
    } finally {
      await rm(bundle, { recursive: true, force: true });
    }

    const permissionsApp = builtinApplicationSchema.parse(
      JSON.parse(readFileSync(resolve(resources, "applications/permissions.json"), "utf8")),
    );
    type Use = { id: string; path: string; panelId: string; inMenu?: boolean; inputs?: Record<string, unknown> };
    const ontology = JSON.parse(readFileSync(resolve(resources, "application-permissions/ontology.json"), "utf8")) as {
      panelUses: Use[];
    };
    for (const [prefix, uses] of [
      ["permissions", (permissionsApp.declaration.panelUses ?? []) as Use[]],
      ["ontology", ontology.panelUses],
    ] as const) {
      const menu = uses.filter(use => use.inMenu !== false).map(use => use.id);
      expect(menu.indexOf(`${prefix}-user-attributes`)).toBe(menu.indexOf(`${prefix}-members`) + 1);
      const use = uses.find(item => item.id === `${prefix}-user-attributes`)!;
      panelCheck.builtinApplicationPanelUseSchema.parse(use);
      expect(use).toMatchObject({ panelId: "builtin-product-governance-user-attributes", path: `/${prefix}/user-attributes` });
      // The row rule editor of a policy links here.
      expect(uses.find(item => item.id === `${prefix}-policy-detail`)?.inputs?.userAttributesPath)
        .toEqual({ literal: `/${prefix}/user-attributes` });
    }

    const grants = JSON.parse(readFileSync(resolve(resources, "authorization/domain-default-object-grants.json"), "utf8"));
    expect(grants.entries["user-management"].keys).toEqual(expect.arrayContaining([
      "permissions/permissions-user-attributes", "ontology/ontology-user-attributes",
    ]));
  }, 30_000);
});
