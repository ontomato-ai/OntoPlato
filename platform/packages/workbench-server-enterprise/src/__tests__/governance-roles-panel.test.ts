import { readFileSync } from "node:fs";
import { mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { describe, expect, it, vi } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { builtinApplicationSchema } from "@ontomato/contracts/platform-identity";
import {
  ADD_ROLE_MEMBERS,
  ADD_ROLE_POLICIES,
  DELETE_ROLE,
  REMOVE_ROLE_MEMBERS,
  REMOVE_ROLE_POLICIES,
  ROLE,
} from "@ontomato/contracts/platform-object-types";
import { installContentLayout } from "@ontomato/workbench-server";

const enterpriseRoot = resolve(__dirname, "../../../..");
const publicRoot = resolve(enterpriseRoot, "../ontomato");
const listPanelDir = resolve(
  enterpriseRoot,
  "packages/platform-admin-enterprise/resources/builtin-panels/governance-roles",
);
const detailPanelDir = resolve(
  enterpriseRoot,
  "packages/platform-admin-enterprise/resources/builtin-panels/governance-role-detail",
);

const REQUIRED_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"] as const;

vi.mock(
  "../../../../../ontomato/packages/workbench-server/src/services/app-builder/sdk",
  async () => {
    const { components } = await import(resolve(publicRoot, "packages/apps-sdk/src/catalogue.ts"));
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

describe("governance-roles & governance-role-detail built-in panel contract & packaging", () => {
  it("passes checkBuiltinPanelSource, readBuiltinProducts, 8-locale parity, and permissions.json registration", async () => {
    installContentLayout({
      runtimeRoot: publicRoot,
      publicSkillsRoot: publicRoot,
      prompts: [],
      knowledgeRoot: publicRoot,
      runtimeResources: [],
    });

    const { checkBuiltinPanelSource } = await import(
      resolve(publicRoot, "agent-skills/ontomato-app-builder/scripts/panel-check.mjs")
    );
    const { platformTypeEntries } = await import(
      resolve(publicRoot, "packages/workbench-server/src/services/product-panels/type-table.ts")
    );
    const { readBuiltinProducts } = await import(
      resolve(publicRoot, "packages/workbench-server/src/services/product-panels/builtin-products.ts")
    );

    const typeMap = platformTypeEntries();
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations
        .filter(
          (operation: { effect: string; target: { source: string } }) =>
            operation.effect === "read" && operation.target.source === "draft",
        )
        .map((operation: { id: string }) => operation.id),
    );

    // 1. Confirm platform:Role owner contract exists in the platform type table
    const roleEntry = typeMap.get(ROLE);
    expect(roleEntry).toBeDefined();
    expect(Object.keys(roleEntry?.reads ?? {})).toEqual(
      expect.arrayContaining([
        "query",
        "record",
        "form",
        "createForm",
        "options",
        "resolve",
        "members",
        "policies",
        "memberCandidates",
        "policyCandidates",
        "contributionWorkflowSteps",
        "effectiveAccess",
        "effectiveAccessCounts",
      ]),
    );
    expect(roleEntry?.operations?.map((op: { id: string }) => op.id)).toEqual(
      expect.arrayContaining([
        `${ROLE}.save`,
        DELETE_ROLE,
        ADD_ROLE_MEMBERS,
        REMOVE_ROLE_MEMBERS,
        ADD_ROLE_POLICIES,
        REMOVE_ROLE_POLICIES,
      ]),
    );

    // 2. Official built-in panel source check for both list and detail panels
    const listCheck = await checkBuiltinPanelSource(listPanelDir, { ...panelCheck, draftReadOperationIds });
    expect(listCheck.panelId).toBe("builtin-product-governance-roles");
    const detailCheck = await checkBuiltinPanelSource(detailPanelDir, { ...panelCheck, draftReadOperationIds });
    expect(detailCheck.panelId).toBe("builtin-product-governance-role-detail");

    // 3. List panel discipline: list-to-detail navigation, create-only name/desc modal, delete in ··· overflow
    const listReg = JSON.parse(readFileSync(resolve(listPanelDir, "registration.json"), "utf8"));
    const listDesc = JSON.parse(readFileSync(resolve(listPanelDir, "panel.json"), "utf8"));
    const listHtml = readFileSync(resolve(listPanelDir, "panel.html"), "utf8");
    const listMod = readFileSync(resolve(listPanelDir, "panel.mjs"), "utf8");
    const listRecipes = readFileSync(resolve(listPanelDir, "recipes.md"), "utf8");

    expect(listReg.panels[0].id).toBe("builtin-product-governance-roles");
    expect(listMod).not.toContain("usePanelData");
    expect(listHtml).not.toContain("PanelData");
    expect(listHtml).not.toContain("@media");
    expect(listHtml).toContain("@container roles-shell");
    expect(listHtml).toContain('@choose="openDetail"');
    expect(listHtml).toContain("['/roleName', '/roleDesc']");
    expect(listMod).toContain("detailPath");
    expect(listMod).not.toContain("/permissions/");
    expect(listDesc.manifest.state.detailPath).toMatchObject({ external: true, default: "" });
    expect(listMod).toContain("usePanelFormDraft");
    expect(listMod).toContain("usePanelBack");
    expect(listRecipes).toContain("detailPath");

    expect(Object.keys(listDesc.manifest.members).sort()).toEqual(["createRoleForm", "rolesList"]);
    const listDef = listDesc.manifest.members.rolesList;
    expect(listDef.id).toBe("builtin-product-8b3d5e21-4c9a-4f17-9d24-200000000001");
    expect(listDef.operations.deleteRole).toEqual({ operation: DELETE_ROLE, target: "row" });
    expect(listDef.config.pageSize).toBe(20);
    expect(listDef.config.columns.map((c: { key: string }) => c.key)).toEqual([
      "roleName",
      "roleId",
      "roleDesc",
      "roleType",
      "memberCount",
      "policyCount",
    ]);
    expect(listDef.config.rowActions.maxVisible).toBe(0);
    expect(listDef.config.rowActions.items).toEqual([
      expect.objectContaining({
        kind: "operation",
        operation: "deleteRole",
        icon: "trash-2",
        tone: "danger",
      }),
    ]);

    const listDeepLinkStates = Object.entries(listDesc.manifest.state)
      .filter(([, def]) => Boolean((def as { deepLink?: boolean }).deepLink))
      .map(([key]) => key)
      .sort();
    expect(listDeepLinkStates).toEqual(["search"]);

    // 4. Detail panel discipline: deepLink selected+tab, 3 tabs, owner operations, pickers, reserved banner
    const detailReg = JSON.parse(readFileSync(resolve(detailPanelDir, "registration.json"), "utf8"));
    const detailDesc = JSON.parse(readFileSync(resolve(detailPanelDir, "panel.json"), "utf8"));
    const detailHtml = readFileSync(resolve(detailPanelDir, "panel.html"), "utf8");
    const detailMod = readFileSync(resolve(detailPanelDir, "panel.mjs"), "utf8");

    expect(detailReg.panels[0].id).toBe("builtin-product-governance-role-detail");
    expect(detailMod).toContain("navigateBack");
    expect(detailMod).not.toContain("usePanelData");
    expect(detailHtml).not.toContain("@media");
    expect(detailHtml).toContain("['/roleName', '/roleDesc']");
    expect(detailHtml).toContain('slot="domainMemberBanner"');
    expect(detailHtml).toContain('slot="rolePoliciesList"');
    expect(detailHtml).toContain('slot="roleMembersList"');
    expect(detailHtml).toContain('slot="roleWorkflowStepsList"');
    expect(detailHtml).toContain('slot="effectiveAccessCounts"');
    expect(detailHtml).toContain('slot="roleEffectiveAccessList"');
    expect(detailHtml).toContain('data-test="tab-summary"');
    expect(detailHtml).toContain('data-test="access-category-select"');
    expect(detailHtml).toContain('slot="policyPicker"');
    expect(detailHtml).toContain('slot="memberPicker"');
    expect(detailDesc.manifest.members.policyPicker.component).toBe("PickerDialog");
    expect(detailDesc.manifest.members.memberPicker.component).toBe("PickerDialog");

    const detailDeepLinkStates = Object.entries(detailDesc.manifest.state)
      .filter(([, def]) => Boolean((def as { deepLink?: boolean }).deepLink))
      .map(([key]) => key)
      .sort();
    expect(detailDeepLinkStates).toEqual(["accessCategory", "selected", "tab"]);

    expect(detailDesc.manifest.members.roleAssignments.operations).toEqual({
      addMembers: ADD_ROLE_MEMBERS,
      removeMembers: REMOVE_ROLE_MEMBERS,
      addPolicies: ADD_ROLE_POLICIES,
      removePolicies: REMOVE_ROLE_POLICIES,
    });
    expect(detailDesc.manifest.members.rolePoliciesList.config.columns.map((c: { key: string }) => c.key))
      .toEqual(["policyName", "policyType", "grantSummary", "otherRoles"]);
    expect(detailDesc.manifest.members.roleMembersList.config.columns.map((c: { key: string }) => c.key))
      .toEqual(["userName", "loginCode", "otherRoles"]);
    expect(detailDesc.manifest.members.roleWorkflowStepsList.config.columns.map((c: { key: string }) => c.key))
      .toEqual(["workflowName", "step", "scope"]);
    expect(detailDesc.manifest.members.effectiveAccessCounts.component).toBe("RecordTemplate");
    expect(detailDesc.manifest.members.roleEffectiveAccessList.component).toBe("ObjectList");
    expect(detailDesc.manifest.members.roleEffectiveAccessList.data).toEqual({
      rows: { read: "effectiveAccess", params: { category: { state: "accessCategory" } } },
    });
    expect(detailDesc.manifest.members.roleEffectiveAccessList.config.columns.map((c: { key: string }) => c.key))
      .toEqual(["category", "object", "permission", "scope", "sources"]);

    // 5. 8-locale message parity for both panels
    for (const [name, desc] of [
      ["governance-roles", listDesc],
      ["governance-role-detail", detailDesc],
    ] as const) {
      const messages = desc.content.messages as Record<string, Record<string, string>>;
      const baseKeys = Object.keys(messages.en).sort();
      expect(baseKeys.length, `${name} messages`).toBeGreaterThanOrEqual(18);
      for (const locale of REQUIRED_LOCALES) {
        expect(messages[locale], `${name} missing locale ${locale}`).toBeDefined();
        expect(Object.keys(messages[locale]!).sort(), `${name} locale key parity ${locale}`).toEqual(baseKeys);
        for (const [k, v] of Object.entries(messages[locale]!)) {
          expect(v.trim().length, `${name} empty message ${locale}.${k}`).toBeGreaterThan(0);
        }
      }
    }

    // 6. Full startup loader validation via readBuiltinProducts
    const bundle = await mkdtemp(resolve(tmpdir(), "governance-roles-builtin-"));
    try {
      await symlink(listPanelDir, resolve(bundle, "governance-roles"));
      await symlink(detailPanelDir, resolve(bundle, "governance-role-detail"));
      await writeFile(resolve(bundle, "index.json"), JSON.stringify(["governance-roles", "governance-role-detail"]));
      const { panels, projections } = await readBuiltinProducts(bundle);

      expect(panels.has("builtin-product-governance-roles")).toBe(true);
      expect(panels.has("builtin-product-governance-role-detail")).toBe(true);
      expect(projections.size).toBe(14);

      const listProjection = projections.get("builtin-product-8b3d5e21-4c9a-4f17-9d24-200000000001");
      expect(listProjection?.componentId).toBe("@ontomato/sdk:ObjectList");
      expect(listProjection?.operations?.deleteRole).toMatchObject({
        operation: { kind: "PlatformOperation", id: DELETE_ROLE },
        target: { row: true },
      });
    } finally {
      await rm(bundle, { recursive: true, force: true });
    }

    // 7. permissions.json panelUses registration for list + detail
    const permissionsApp = builtinApplicationSchema.parse(
      JSON.parse(
        readFileSync(
          resolve(enterpriseRoot, "packages/data-engine-enterprise/src/main/resources/applications/permissions.json"),
          "utf8",
        ),
      ),
    );
    const rolesUse = permissionsApp.declaration.panelUses?.find((use) => use.id === "permissions-roles");
    expect(rolesUse).toBeDefined();
    panelCheck.builtinApplicationPanelUseSchema.parse(rolesUse);
    expect(rolesUse).toMatchObject({
      id: "permissions-roles",
      pageKey: "permissions-roles",
      panelId: "builtin-product-governance-roles",
      path: "/permissions/roles",
    });
    for (const locale of REQUIRED_LOCALES) {
      expect(rolesUse!.names?.[locale]?.trim().length).toBeGreaterThan(0);
      expect(rolesUse!.descriptions?.[locale]?.trim().length).toBeGreaterThan(0);
    }

    const roleDetailUse = permissionsApp.declaration.panelUses?.find((use) => use.id === "permissions-role-detail");
    expect(roleDetailUse).toBeDefined();
    panelCheck.builtinApplicationPanelUseSchema.parse(roleDetailUse);
    expect(roleDetailUse).toMatchObject({
      id: "permissions-role-detail",
      pageKey: "permissions-role-detail",
      panelId: "builtin-product-governance-role-detail",
      path: "/permissions/roles/detail",
    });
    expect(roleDetailUse!.inMenu).toBe(false);
  }, 30_000);
});
