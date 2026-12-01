import { existsSync, readFileSync } from "node:fs";
import { mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { beforeAll, describe, expect, it, vi } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { components } from "../../../../../ontomato/packages/apps-sdk/src/catalogue";
import { installContentLayout } from "../../../../../ontomato/packages/workbench-server/src/content/layout";

vi.mock("../../../../../ontomato/packages/workbench-server/src/services/app-builder/sdk", () => ({
  readCurrentAppSdkComponents: async () => ({
    version: "test",
    digest: "0".repeat(64),
    catalogue: {
      version: "test",
      components: components.map((component) => ({
        ...component,
        ports: { props: [], slots: [], events: [] },
      })),
    },
  }),
}));

const REQUIRED_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"] as const;
const ENTERPRISE_ROOT = path.resolve(__dirname, "../../../..");
const PUBLIC_ROOT = path.resolve(ENTERPRISE_ROOT, "../ontomato");
const PANELS_ROOT = path.join(ENTERPRISE_ROOT, "packages/platform-admin-enterprise/resources/builtin-panels");
const CATALOG_DIR = path.join(PANELS_ROOT, "governance-members");
const DETAIL_DIR = path.join(PANELS_ROOT, "governance-member-detail");
const PERMISSIONS_APP_FILE = path.join(
  ENTERPRISE_ROOT,
  "packages/data-engine-enterprise/src/main/resources/applications/permissions.json",
);

beforeAll(() => {
  installContentLayout({
    runtimeRoot: process.cwd(),
    publicSkillsRoot: process.cwd(),
    prompts: [],
    knowledgeRoot: process.cwd(),
    runtimeResources: [],
  });
});

function assertEightLocaleMessages(messages: Record<string, Record<string, string>>, label: string) {
  for (const locale of REQUIRED_LOCALES) {
    expect(messages[locale], `${label}: missing locale ${locale}`).toBeDefined();
  }
  const baseKeys = Object.keys(messages.en!).sort();
  expect(baseKeys.length, `${label}: expected non-empty en message table`).toBeGreaterThan(0);
  for (const locale of REQUIRED_LOCALES) {
    const table = messages[locale]!;
    expect(Object.keys(table).sort(), `${label}: key mismatch in locale ${locale}`).toEqual(baseKeys);
    for (const [key, value] of Object.entries(table)) {
      expect(typeof value, `${label}: ${locale}.${key} must be a string`).toBe("string");
      expect(value.trim().length, `${label}: ${locale}.${key} must be non-empty`).toBeGreaterThan(0);
    }
  }
}

describe("governance members built-in panels", () => {
  it("passes checkBuiltinPanelSource, readBuiltinProducts, permissions.json production wiring, and Skill v1.5.2 guards", async () => {
    const { readBuiltinProducts } = await import(
      "../../../../../ontomato/packages/workbench-server/src/services/product-panels/builtin-products"
    );
    const { platformTypeEntries } = await import(
      "../../../../../ontomato/packages/workbench-server/src/services/product-panels/type-table"
    );
    const { checkBuiltinPanelSource } = await import(
      path.join(PUBLIC_ROOT, "agent-skills/ontomato-app-builder/scripts/panel-check.mjs")
    );
    const typeMap = platformTypeEntries();
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations
        .filter((operation) => operation.effect === "read" && operation.target.source === "draft")
        .map((operation) => operation.id),
    );

    // 1. Official source checks on both built-in panels (all 5 required workspace files).
    for (const dir of [CATALOG_DIR, DETAIL_DIR]) {
      for (const file of ["registration.json", "panel.json", "panel.html", "panel.mjs", "recipes.md"]) {
        expect(existsSync(path.join(dir, file)), `missing ${file} in ${dir}`).toBe(true);
      }
      await checkBuiltinPanelSource(dir, { ...panelCheck, draftReadOperationIds });
    }

    // 2. Full startup expansion and reference check through readBuiltinProducts.
    const bundle = await mkdtemp(path.join(tmpdir(), "enterprise-governance-members-"));
    try {
      await symlink(CATALOG_DIR, path.join(bundle, "governance-members"));
      await symlink(DETAIL_DIR, path.join(bundle, "governance-member-detail"));
      await writeFile(path.join(bundle, "index.json"), JSON.stringify(["governance-members", "governance-member-detail"]));

      const { panels, projections } = await readBuiltinProducts(bundle);

      expect(panels.size).toBe(2);
      const catalogPanel = panels.get("builtin-product-governance-members");
      const detailPanel = panels.get("builtin-product-governance-member-detail");
      expect(catalogPanel).toBeDefined();
      expect(detailPanel).toBeDefined();
      expect(projections.size).toBe(21);

      // Verify catalog state & deepLink hygiene.
      expect(catalogPanel!.manifest.state.search?.deepLink).toBe(true);
      expect(catalogPanel!.manifest.state.inspectPolicy?.deepLink).toBe(true);
      expect(catalogPanel!.manifest.state.creating?.deepLink).not.toBe(true);
      expect(catalogPanel!.manifest.state.addingMember?.deepLink).not.toBe(true);
      expect(catalogPanel!.manifest.state.batchApiKeyDialog?.deepLink).not.toBe(true);

      // Verify catalog row operations, hideWhenUnavailable on API key actions, and secret/batch operations.
      const listMember = catalogPanel!.manifest.members.list;
      expect(listMember && "target" in listMember && "projectionId" in listMember.target).toBe(true);
      const listProjection = listMember && "target" in listMember && "projectionId" in listMember.target
        ? projections.get(listMember.target.projectionId)
        : undefined;
      expect(listProjection?.operations?.resetPassword?.operation).toEqual({ kind: "PlatformOperation", id: "users.resetPassword" });
      expect(listProjection?.operations?.generateApiKey?.operation).toEqual({ kind: "PlatformOperation", id: "users.generateApiKey" });
      expect(listProjection?.operations?.regenerateApiKey?.operation).toEqual({ kind: "PlatformOperation", id: "users.regenerateApiKey" });
      expect(listProjection?.operations?.revokeApiKey?.operation).toEqual({ kind: "PlatformOperation", id: "users.revokeApiKey" });
      expect(listProjection?.operations?.remove?.operation).toEqual({ kind: "PlatformOperation", id: "users.remove" });

      const rowActionsCfg = listProjection?.config?.rowActions as {
        width?: number;
        items: Array<{ kind: string; id?: string; icon?: string; tone?: string; operation?: string; hideWhenUnavailable?: boolean }>;
      };
      expect(listProjection?.config?.searchable).toBe(false);
      expect(rowActionsCfg.width).toBe(120);
      expect(rowActionsCfg.items.find((entry) => entry.id === "detail")).toBeUndefined();
      expect(rowActionsCfg.items.find((entry) => entry.id === "permissions")).toBeUndefined();
      expect(rowActionsCfg.items.find((entry) => entry.id === "assignRoles")).toMatchObject({ icon: "user-cog", tone: "primary" });
      expect(rowActionsCfg.items.filter((entry) => entry.kind === "local")).toHaveLength(1);
      const columns = (listProjection?.config?.columns as Array<{ key: string; wrap?: boolean }>);
      expect(columns.find((col) => col.key === "roles")?.wrap).toBe(true);
      const rowActionItems = rowActionsCfg.items;
      for (const opName of ["generateApiKey", "regenerateApiKey", "revokeApiKey"]) {
        const item = rowActionItems.find((entry) => entry.kind === "operation" && entry.operation === opName);
        expect(item?.hideWhenUnavailable, `catalog row action ${opName} must set hideWhenUnavailable: true`).toBe(true);
      }

      const rolePickerMember = catalogPanel!.manifest.members.addRolePicker;
      const rolePickerProjection = rolePickerMember && "target" in rolePickerMember && "projectionId" in rolePickerMember.target
        ? projections.get(rolePickerMember.target.projectionId)
        : undefined;
      expect(rolePickerProjection?.config?.layout).toBe("compact");
      expect(rolePickerProjection?.config?.showFooter).toBe(false);

      // Verify batch API key & add-member operations on catalog bind all schema params cleanly.
      const addMember = catalogPanel!.manifest.members.addMemberSubmit;
      const addMemberProjection = addMember && "target" in addMember && "projectionId" in addMember.target
        ? projections.get(addMember.target.projectionId)
        : undefined;
      expect(addMemberProjection?.operations?.addMember?.operation).toEqual({
        kind: "PlatformOperation",
        id: "users.addMember",
      });
      expect(Object.keys(addMemberProjection?.operations?.addMember?.params ?? {}).sort()).toEqual([
        "loginCode",
        "roleIds",
        "userId",
      ]);

      const batchApiKeyMember = catalogPanel!.manifest.members.batchApiKeySubmit;
      const batchApiKeyProjection = batchApiKeyMember && "target" in batchApiKeyMember && "projectionId" in batchApiKeyMember.target
        ? projections.get(batchApiKeyMember.target.projectionId)
        : undefined;
      expect(batchApiKeyProjection?.operations?.issueApiKeyBatch?.operation).toEqual({
        kind: "PlatformOperation",
        id: "users.issueApiKeyBatch",
      });
      expect(Object.keys(batchApiKeyProjection?.operations?.issueApiKeyBatch?.params ?? {}).sort()).toEqual([
        "regenerate",
        "scope",
        "userIds",
      ]);

      const assignRolesMember = catalogPanel!.manifest.members.assignRolesForm;
      const assignRolesProjection = assignRolesMember && "target" in assignRolesMember && "projectionId" in assignRolesMember.target
        ? projections.get(assignRolesMember.target.projectionId)
        : undefined;
      expect(assignRolesProjection?.data?.form?.read).toBe("form");
      expect(assignRolesProjection?.operations?.save?.operation).toEqual({ kind: "PlatformOperation", id: "platform:User.save" });
      expect(assignRolesProjection?.config?.actions).toBe("none");
      expect(assignRolesProjection?.config?.groups).toEqual([{ key: "roles", fields: ["/roleIds"] }]);
      expect(assignRolesProjection?.config?.unassignedFields).toBe("omit");
      expect(catalogPanel!.manifest.state.assigningRoles?.deepLink).not.toBe(true);
      expect(catalogPanel!.manifest.state.assigningMember?.deepLink).not.toBe(true);

      // Verify detail state, header API key hideWhenUnavailable, bordered summary without effectiveMetrics, and shared effectiveAccess reads.
      expect(detailPanel!.manifest.state.selected?.deepLink).toBe(true);
      expect(detailPanel!.manifest.state.tab?.deepLink).toBe(true);
      expect(detailPanel!.manifest.state.accessCategory?.deepLink).toBe(true);
      expect(detailPanel!.manifest.state.inspectPolicy?.deepLink).toBe(true);

      // The access tab binds one PanelData member to the member access reads and the grant into a chosen policy.
      const accessMember = detailPanel!.manifest.members.accessInspect;
      const accessProjection = accessMember && "target" in accessMember && "projectionId" in accessMember.target
        ? projections.get(accessMember.target.projectionId)
        : undefined;
      expect(accessProjection?.operations).toEqual({
        accessContext: {
          operation: { kind: "PlatformOperation", id: "users.accessContext" },
          target: { input: "member" },
        },
        inspectAccess: {
          operation: { kind: "PlatformOperation", id: "users.inspectAccess" },
          target: { input: "member" },
        },
        grantAccess: { operation: { kind: "PlatformOperation", id: "users.grantAccess" } },
      });
      expect(detailPanel!.manifest.state.dataScope?.deepLink).not.toBe(true);
      expect(detailPanel!.manifest.members.effectiveMetrics).toBeUndefined();
      const summaryMember = detailPanel!.manifest.members.effectiveSummary;
      const summaryProjection = summaryMember && "target" in summaryMember && "projectionId" in summaryMember.target
        ? projections.get(summaryMember.target.projectionId)
        : undefined;
      expect(summaryProjection?.config?.bordered).toBe(true);

      for (const slotName of ["generateApiKeyBtn", "regenerateApiKeyBtn", "revokeApiKeyBtn"] as const) {
        const member = detailPanel!.manifest.members[slotName];
        const projection = member && "target" in member && "projectionId" in member.target
          ? projections.get(member.target.projectionId)
          : undefined;
        expect(projection?.config?.hideWhenUnavailable, `detail ${slotName} must set hideWhenUnavailable: true`).toBe(true);
      }

      const detailReadNames = new Set(
        Object.values(detailPanel!.manifest.members).flatMap((member) => {
          if (!("target" in member) || !("projectionId" in member.target)) return [];
          const proj = projections.get(member.target.projectionId);
          return Object.values(proj?.data ?? {}).map((datum) => datum.read);
        }),
      );
      for (const expectedRead of ["record", "form", "effectivePermissions", "effectiveAccess", "effectiveAccessCounts", "effectiveOrgShares"]) {
        expect(detailReadNames.has(expectedRead), `detail panel missing read '${expectedRead}'`).toBe(true);
      }

      // The effective-permission tab uses ObjectList + RecordTemplate bound to the shared owner reads (no PanelData split).
      expect(detailPanel!.manifest.members.effectiveAccess).toBeUndefined();
      const effectiveAccessListMember = detailPanel!.manifest.members.effectiveAccessList;
      const effectiveAccessListProjection = effectiveAccessListMember && "target" in effectiveAccessListMember && "projectionId" in effectiveAccessListMember.target
        ? projections.get(effectiveAccessListMember.target.projectionId)
        : undefined;
      expect(effectiveAccessListProjection?.componentId).toBe("@ontomato/sdk:ObjectList");
      expect(effectiveAccessListProjection?.data?.rows?.read).toBe("effectiveAccess");
      expect(
        (effectiveAccessListProjection?.config?.columns as Array<{ key: string }>).map((c) => c.key),
      ).toEqual(["category", "object", "permission", "scope", "sources"]);

      const effectiveAccessCountsMember = detailPanel!.manifest.members.effectiveAccessCounts;
      const effectiveAccessCountsProjection = effectiveAccessCountsMember && "target" in effectiveAccessCountsMember && "projectionId" in effectiveAccessCountsMember.target
        ? projections.get(effectiveAccessCountsMember.target.projectionId)
        : undefined;
      expect(effectiveAccessCountsProjection?.componentId).toBe("@ontomato/sdk:RecordTemplate");
      expect(effectiveAccessCountsProjection?.data?.record?.read).toBe("effectiveAccessCounts");

      // 3. Static discipline assertions: zero usePanelData/PanelData, zero @media, zero <sdk-tabs>,
      //    container queries, and unsaved-changes dialog guard (:model-value + :before-close + usePanelFormDraft + usePanelBack).
      for (const [label, panel] of [
        ["governance-members", catalogPanel!],
        ["governance-member-detail", detailPanel!],
      ] as const) {
        const html = panel.content.html;
        const mod = panel.content.module ?? "";
        expect(mod, `${label} must not import or call usePanelData`).not.toContain("usePanelData");
        expect(html, `${label} must not reference PanelData`).not.toContain("PanelData");
        expect(html, `${label} must not use @media`).not.toContain("@media");
        expect(html, `${label} must use @container`).toContain("@container");
        expect(html, `${label} must not use <sdk-tabs>`).not.toContain("<sdk-tabs");
        expect(html, `${label} must not use <el- or --el-`).not.toMatch(/<el-|--el-/);
        expect(mod, `${label} must use usePanelFormDraft`).toContain("usePanelFormDraft");
        if (label === "governance-members") {
          expect(mod, `${label} must use usePanelBack`).toContain("usePanelBack");
        } else {
          expect(mod, `${label} must use navigateBack`).toContain("navigateBack");
        }

        // Every SDK panel helper the module calls must be imported: a dropped import leaves the page dead at runtime
        // while the contract checks above still pass.
        const imported = new Set(
          [...mod.matchAll(/import\s*\{([^}]*)\}\s*from\s*"@ontomato\/sdk\/panel"/g)]
            .flatMap((match) => match[1]!.split(","))
            .map((name) => name.trim())
            .filter((name) => name.length > 0),
        );
        const called = new Set(
          [...mod.matchAll(/\b(usePanel[A-Za-z]+|mountPanel)\s*\(/g)].map((match) => match[1]!),
        );
        expect([...called].filter((name) => !imported.has(name))).toEqual([]);
      }

      expect(catalogPanel!.content.html).toContain(':model-value="creating"');
      expect(catalogPanel!.content.html).toContain(':before-close="beforeCloseCreate"');
      expect(catalogPanel!.content.html).toContain(':close-on-click-modal="!createDraft?.saving"');
      expect(catalogPanel!.content.html).toContain(':model-value="assigningRoles"');
      expect(catalogPanel!.content.html).toContain(':before-close="beforeCloseAssignRoles"');
      expect(catalogPanel!.content.html).toContain(':close-on-click-modal="!assignRolesDraft?.saving"');
      expect(catalogPanel!.content.html).not.toContain('v-if="checkedCount === 0"');
      expect(catalogPanel!.content.html).toContain('#batch-actions');
      expect(catalogPanel!.content.module).toContain('usePanelFormDraft("assignRolesForm"');
      expect(catalogPanel!.content.module).toContain('forms: "assignRolesForm"');
      expect(catalogPanel!.content.module).toContain('panelAddress(roleDetailPath.value, { selected: ref.primaryKey })');
      expect(catalogPanel!.content.module).not.toContain("/permissions/");
      expect(detailPanel!.content.module).not.toContain("/permissions/");
      expect(catalogPanel!.manifest.state.detailPath).toMatchObject({ external: true, default: "" });
      expect(catalogPanel!.manifest.state.roleDetailPath).toMatchObject({ external: true, default: "" });
      expect(detailPanel!.manifest.state.catalogPath).toMatchObject({ external: true, default: "" });
      expect(detailPanel!.manifest.state.policiesPath).toMatchObject({ external: true, default: "" });
      expect(detailPanel!.manifest.state.policyDetailPath).toMatchObject({ external: true, default: "" });
      expect(catalogPanel!.content.module).not.toContain('.catch(() => undefined)');
      expect(catalogPanel!.content.html).toContain('@navigate="onListNavigate"');
      expect(catalogPanel!.content.html).not.toContain('#cell-roles');
      expect(catalogPanel!.content.html).not.toContain("panel.refresh");
      expect(catalogPanel!.content.module).not.toContain("if (saved?.primaryKey)");
      expect(catalogPanel!.content.module).toContain('usePanelOperation("batchApiKeySubmit", "issueApiKeyBatch"');
      expect(catalogPanel!.content.html).toContain("batchApiKeyUnavailableReason");
      expect(detailPanel!.content.html).not.toContain("effectiveMetrics");
      expect(detailPanel!.content.html).not.toContain("columnsDialogOpen");
      expect(detailPanel!.content.html).not.toContain("member-access-table");
      expect(detailPanel!.content.html).toContain('slot="effectiveAccessCounts"');
      expect(detailPanel!.content.html).toContain('slot="effectiveAccessList"');
      expect(detailPanel!.content.html).toContain('data-test="access-category-select"');
      expect(detailPanel!.content.module).toContain("accessContextOp.state.value.status");
      expect(detailPanel!.content.html).toContain("<sdk-popover");

      // 4. Verify 8-locale completeness & key parity for both panels.
      assertEightLocaleMessages(
        JSON.parse(readFileSync(path.join(CATALOG_DIR, "panel.json"), "utf8")).content.messages,
        "governance-members",
      );
      assertEightLocaleMessages(
        JSON.parse(readFileSync(path.join(DETAIL_DIR, "panel.json"), "utf8")).content.messages,
        "governance-member-detail",
      );

      // 5. Verify the formal member entries in permissions.json.
      const permissionsApp = JSON.parse(readFileSync(PERMISSIONS_APP_FILE, "utf8"));
      const panelUses = permissionsApp.declaration.panelUses as Array<Record<string, unknown>>;
      expect(Array.isArray(panelUses)).toBe(true);

      const catalogUse = panelUses.find((use) => use.id === "permissions-members");
      const detailUse = panelUses.find((use) => use.id === "permissions-member-detail");
      expect(catalogUse).toBeDefined();
      expect(detailUse).toBeDefined();

      panelCheck.builtinApplicationPanelUseSchema.parse(catalogUse);
      panelCheck.builtinApplicationPanelUseSchema.parse(detailUse);
      expect(catalogUse!.panelId).toBe("builtin-product-governance-members");
      expect(catalogUse!.pageKey).toBe("permissions-members");
      expect(catalogUse!.path).toBe("/permissions/members");
      expect(catalogUse!).not.toHaveProperty("access");
      expect(detailUse!.panelId).toBe("builtin-product-governance-member-detail");
      expect(detailUse!.pageKey).toBe("permissions-member-detail");
      expect(detailUse!.path).toBe("/permissions/members/detail");
      expect(detailUse!).not.toHaveProperty("access");
      expect(detailUse!.inMenu).toBe(false);

      for (const field of ["names", "descriptions"] as const) {
        const localized = catalogUse![field] as Record<string, string>;
        for (const locale of REQUIRED_LOCALES) {
          expect(localized?.[locale]?.trim().length, `permissions.json ${field}.${locale} missing`).toBeGreaterThan(0);
        }
      }

      expect(
        existsSync(path.join(ENTERPRISE_ROOT, "packages/platform-admin-enterprise/src/permission-center/members/UserManager.vue")),
      ).toBe(false);
    } finally {
      await rm(bundle, { recursive: true, force: true });
    }
  }, 30_000);
});
