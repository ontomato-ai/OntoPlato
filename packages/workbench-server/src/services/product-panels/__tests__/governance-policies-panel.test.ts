import { readFileSync } from "node:fs";
import { mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { runInNewContext } from "node:vm";
import { describe, expect, it, vi } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { builtinApplicationSchema } from "@ontomato/contracts/platform-identity";
import {
  DELETE_PERMISSION_POLICY,
  GRANT_POLICY_ENTRIES,
  LIST_PENDING_POLICY_GRANTS,
  LIST_PENDING_POLICY_GRANTS_SUMMARY,
  PERMISSION_POLICY,
  PREVIEW_POLICY_ENTRY_GRANT,
  RESOLVE_PENDING_POLICY_GRANT,
} from "@ontomato/contracts/platform-object-types";

const repoRoot = resolve(__dirname, "../../../../../..");
const catalogPanelDir = resolve(
  repoRoot,
  "packages/platform-admin/resources/builtin-panels/governance-policies",
);
const detailPanelDir = resolve(
  repoRoot,
  "packages/platform-admin/resources/builtin-panels/governance-policy-detail",
);

const REQUIRED_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"] as const;

type PickerKindOption = {
  value: string;
  creationField?: string;
};

type MockFormField = {
  path: string;
  readOnly?: boolean;
  control?: { options?: Array<{ value: string; label?: string }>; rows?: unknown[] };
};

function pickerKindOptionsFor(
  tab: { key: string; kinds: unknown[] },
  fields?: MockFormField[],
) {
  const detailMod = readFileSync(resolve(detailPanelDir, "panel.mjs"), "utf8");
  const fieldNameOfSource = detailMod.match(/function fieldNameOf\(pointer\) \{[\s\S]*?\n\}/u)?.[0];
  const kindSupportsPickerSource = detailMod.match(/function kindSupportsPicker\(kind\) \{[\s\S]*?\n {4}\}/u)?.[0];
  const pickerArrowSource = detailMod.match(
    /const pickerKindOptions = computed\((\(\) => \{[\s\S]*?\n {4}\})\);/u,
  )?.[1];
  expect(fieldNameOfSource).toBeDefined();
  expect(kindSupportsPickerSource).toBeDefined();
  expect(pickerArrowSource).toBeDefined();
  const fieldsByPath = new Map((fields ?? []).map((f) => [f.path, f]));
  const buildOptions = runInNewContext(`${fieldNameOfSource}\n${kindSupportsPickerSource}\n(${pickerArrowSource})`, {
    activeTabDef: { value: tab },
    findField: (path: string) => fieldsByPath.get(path) ?? { path, readOnly: false, control: { options: [{ value: "none" }, { value: "use" }], rows: [] } },
    matrixMeta: (kind: { field: string }) => {
      const f = fieldsByPath.get(kind.field);
      return {
        rows: f?.control?.rows ?? [],
        options: f?.control?.options ?? [{ value: "none" }, { value: "use" }],
      };
    },
    t: (key: string) => key,
  }) as () => PickerKindOption[];
  return buildOptions();
}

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

describe("governance-policies & governance-policy-detail built-in panel contract & packaging", () => {
  it("passes checkBuiltinPanelSource, readBuiltinProducts, 8-locale parity, permissions.json wiring, and avoids usePanelData", async () => {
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
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations
        .filter(
          (operation: { effect: string; target: { source: string } }) =>
            operation.effect === "read" && operation.target.source === "draft",
        )
        .map((operation: { id: string }) => operation.id),
    );

    // 1. Confirm platform:PermissionPolicy owner contract exists in the platform type table
    const policyEntry = typeMap.get(PERMISSION_POLICY);
    expect(policyEntry).toBeDefined();
    expect(Object.keys(policyEntry?.reads ?? {})).toEqual(
      expect.arrayContaining(["query", "record", "form", "createForm", "options", "resolve"]),
    );
    expect(policyEntry?.operations?.map((op: { id: string }) => op.id)).toEqual(
      expect.arrayContaining([
        `${PERMISSION_POLICY}.save`,
        DELETE_PERMISSION_POLICY,
        PREVIEW_POLICY_ENTRY_GRANT,
        GRANT_POLICY_ENTRIES,
        LIST_PENDING_POLICY_GRANTS,
        LIST_PENDING_POLICY_GRANTS_SUMMARY,
        RESOLVE_PENDING_POLICY_GRANT,
      ]),
    );

    // 2. Official built-in panel source checks for both panels
    const catalogCheck = await checkBuiltinPanelSource(catalogPanelDir, {
      ...panelCheck,
      draftReadOperationIds,
    });
    expect(catalogCheck.panelId).toBe("builtin-product-governance-policies");

    const detailCheck = await checkBuiltinPanelSource(detailPanelDir, {
      ...panelCheck,
      draftReadOperationIds,
    });
    expect(detailCheck.panelId).toBe("builtin-product-governance-policy-detail");

    // 3. Source & structural discipline for catalog panel
    const catalogReg = JSON.parse(readFileSync(resolve(catalogPanelDir, "registration.json"), "utf8"));
    const catalogDesc = JSON.parse(readFileSync(resolve(catalogPanelDir, "panel.json"), "utf8"));
    const catalogHtml = readFileSync(resolve(catalogPanelDir, "panel.html"), "utf8");
    const catalogMod = readFileSync(resolve(catalogPanelDir, "panel.mjs"), "utf8");
    const catalogRecipes = readFileSync(resolve(catalogPanelDir, "recipes.md"), "utf8");

    expect(catalogReg.panels[0].id).toBe("builtin-product-governance-policies");
    expect(catalogMod).not.toContain("usePanelData");
    expect(catalogHtml).not.toContain("PanelData");
    expect(catalogHtml).not.toContain(":deep(");
    expect(catalogHtml).not.toContain("::v-deep");
    expect(catalogHtml).not.toContain("@media");
    expect(catalogHtml).toContain("@container policies-shell");
    expect(catalogHtml).toContain(':model-value="creating"');
    expect(catalogHtml).toContain(':before-close="handleDialogClose"');
    expect(catalogHtml).toContain('icon="plus"');
    expect(catalogHtml).toContain("#filters");
    expect(catalogHtml).not.toContain("min-width: 820px");
    expect(catalogMod).toContain("usePanelFormDraft");
    expect(catalogMod).toContain("usePanelBack");
    expect(catalogMod).not.toContain("/permissions/");
    expect(catalogDesc.manifest.state.detailPath).toMatchObject({ external: true, default: "" });
    expect(catalogRecipes).toContain("detailPath");
    expect(catalogRecipes).toContain(DELETE_PERMISSION_POLICY);

    const listDef = catalogDesc.manifest.members.policiesList;
    expect(listDef.component).toBe("ObjectList");
    expect(listDef.type).toBe(PERMISSION_POLICY);
    expect(listDef.data).toEqual({ rows: "query" });
    expect(listDef.operations.deletePolicy).toEqual({
      operation: DELETE_PERMISSION_POLICY,
      target: "row",
    });
    expect(listDef.config.layout).toBe("table");
    expect(listDef.config.searchable).toBe(false);
    expect(listDef.config.pageSize).toBe(20);
    expect(listDef.config.pageSizes).toEqual([20, 50, 100]);
    expect(listDef.config.emptyHint).toBeUndefined();
    expect(listDef.config.columns.map((c: { key: string }) => c.key)).toEqual([
      "postName",
      "postTypeLabel",
      "defaultPolicyBadge",
      "permissionSummary",
      "postDesc",
    ]);
    expect(listDef.config.rowActions.maxVisible).toBe(0);
    expect(listDef.config.rowActions.width).toBe(76);
    expect(listDef.config.rowActions.items).toEqual([
      expect.objectContaining({
        kind: "operation",
        operation: "deletePolicy",
        icon: "trash-2",
        tone: "danger",
      }),
    ]);
    expect(listDef.config.rowActions.items[0].disabledWhen).toBeUndefined();
    expect(catalogHtml).toContain("#cell-defaultPolicyBadge");
    expect(catalogHtml).toContain("#cell-permissionSummary");

    // 4. Source & structural discipline for detail panel
    const detailReg = JSON.parse(readFileSync(resolve(detailPanelDir, "registration.json"), "utf8"));
    const detailDesc = JSON.parse(readFileSync(resolve(detailPanelDir, "panel.json"), "utf8"));
    const detailHtml = readFileSync(resolve(detailPanelDir, "panel.html"), "utf8");
    const detailMod = readFileSync(resolve(detailPanelDir, "panel.mjs"), "utf8");
    const detailRecipes = readFileSync(resolve(detailPanelDir, "recipes.md"), "utf8");

    expect(detailReg.panels[0].id).toBe("builtin-product-governance-policy-detail");
    expect(detailMod).not.toContain("usePanelData");
    expect(detailHtml).not.toContain("PanelData");
    expect(detailHtml).not.toContain(":deep(");
    expect(detailHtml).not.toContain("::v-deep");
    expect(detailHtml).not.toContain("@media");
    expect(detailHtml).toContain("<object-form-fields");
    // No parent policy and no sort value on the page; both keep the stored values on save.
    expect(detailHtml).not.toContain("'/parentId'");
    expect(detailHtml).not.toContain("'/sort'");
    // Management function groups: one row per group, columns for group/op-count/view/change, set through the form handle.
    expect(detailHtml).toContain("data-op-table");
    expect(detailHtml).toContain("data-op-group-row");
    expect(detailHtml).toContain('data-action="management-all-readonly"');
    expect(detailHtml).toContain('data-action="management-clear"');
    expect(detailHtml).toContain('t("detail.accessView")');
    expect(detailHtml).toContain('t("detail.accessChange")');
    expect(detailMod).toContain('"/managementGroups"');
    expect(detailHtml).not.toContain("'/menuIds'");
    expect(detailHtml).not.toContain("'/apiIds'");
    expect(detailHtml).toContain('slot="defaultPolicyBanner"');
    expect(detailHtml).toContain('slot="policyAccess"');
    // The three one-level tabs still come from the owner's vocabulary, but each tab now lists only granted rows.
    expect(detailHtml).toContain('data-grant-pane');
    expect(detailHtml).not.toContain('data-grant-block');
    expect(detailHtml).toContain('data-action="open-grant-picker"');
    expect(detailHtml).toContain('data-grant-restriction-notice');
    expect(detailHtml).toContain('data-picker-restriction-notice');
    expect(detailHtml).toContain('detail.entryUsageHint');
    expect(detailHtml).not.toContain('data-section="basic"');
    expect(detailHtml).toContain('detail.usageSummary');
    expect(detailHtml).toContain('detail.draftImpact');
    expect(detailHtml).toContain('data-action="open-pending-grants"');
    expect(detailHtml).toContain('data-action="inspect-access-link"');
    expect(detailHtml).toContain('data-dialog="pending-grants"');
    expect(detailHtml).not.toContain("'/panelGrants'");
    expect(detailHtml).not.toContain("'/agentGrants'");
    expect(detailHtml).toContain('data-dialog="entry-grant-preview"');
    expect(detailHtml).toContain(':model-value="entryPreviewOpen"');
    expect(detailHtml).toContain(':before-close="closeEntryPreview"');
    expect(detailHtml).toContain('class="policy-tablist"');
    expect(detailHtml).not.toContain('<sdk-segmented');
    expect(detailHtml).toContain('data-action="more-actions"');
    expect(detailHtml).toContain('t("detail.managementGroupColumn")');
    expect(detailHtml).toContain('t("detail.managementOpsColumn")');
    expect(detailHtml).not.toContain('data-op-group=');
    expect(detailHtml).toContain('<sdk-drawer');
    expect(detailHtml).not.toContain("policy-editor-raw-name");
    expect(detailHtml).not.toContain("policy-mode-tabs");
    expect(detailHtml).not.toContain("detail.rowUnconfigured");
    expect(detailHtml).toContain(':parent="activeClassParent"');
    expect(detailMod).toContain("grantVocabulary");
    expect(detailMod).toContain("grantRestrictionNotice");
    expect(detailMod).toContain("kindSupportsPicker");
    expect(detailMod).not.toContain("activeTabBlocks");
    expect(detailMod).toContain("inspectPolicy");
    expect(detailMod).toContain("usePanelFormDraft");
    expect(detailMod).toContain("navigateBack");
    expect(detailMod).not.toContain("/permissions/");
    expect(detailHtml).not.toContain("/permissions/");
    expect(detailDesc.manifest.state.catalogPath).toMatchObject({ external: true, default: "" });
    expect(detailDesc.manifest.state.membersPath).toMatchObject({ external: true, default: "" });
    expect(detailDesc.manifest.state.roleDetailPath).toMatchObject({ external: true, default: "" });
    expect(detailDesc.manifest.state.userAttributesPath).toMatchObject({ external: true, default: "" });
    expect(detailRecipes).toContain("catalogPath");
    expect(detailRecipes).toContain("/managementGroups");

    // OperationButton & InfoBanner members
    expect(detailDesc.manifest.members.deletePolicy).toMatchObject({
      component: "OperationButton",
      target: "selected",
      operation: DELETE_PERMISSION_POLICY,
      config: { operation: "delete" },
    });
    expect(detailDesc.manifest.members.defaultPolicyBanner).toMatchObject({
      id: "builtin-product-7c2f4a19-5d8b-4e36-9a12-310000000005",
      component: "InfoBanner",
      target: "selected",
      data: { record: "record" },
      config: { field: "defaultPolicyBadge", hideWhenEmpty: true },
    });

    // Public state declarations
    expect(detailDesc.manifest.state.selected).toMatchObject({
      type: { kind: "object", objectType: PERMISSION_POLICY },
      deepLink: true,
      external: true,
    });
    expect(detailDesc.manifest.state.tab).toMatchObject({
      type: { kind: "scalar", type: "string" },
      deepLink: true,
    });
    expect(detailDesc.manifest.state.selectedClass).toBeUndefined();
    expect(detailDesc.manifest.state.dataMode).toBeUndefined();

    // 5. 8-locale message completeness for both panels
    for (const [panelName, desc] of [
      ["governance-policies", catalogDesc],
      ["governance-policy-detail", detailDesc],
    ] as const) {
      const messages = desc.content.messages as Record<string, Record<string, string>>;
      const baseKeys = Object.keys(messages.en).sort();
      expect(baseKeys.length, `${panelName} messages count`).toBeGreaterThanOrEqual(15);
      for (const locale of REQUIRED_LOCALES) {
        expect(messages[locale], `${panelName} missing locale ${locale}`).toBeDefined();
        expect(Object.keys(messages[locale]!).sort(), `${panelName} key parity for ${locale}`).toEqual(baseKeys);
        for (const [k, v] of Object.entries(messages[locale]!)) {
          expect(v.trim().length, `empty message ${panelName}.${locale}.${k}`).toBeGreaterThan(0);
        }
      }
    }

    // 6. Full startup loader validation via readBuiltinProducts for both panels together
    const bundle = await mkdtemp(resolve(tmpdir(), "governance-policies-builtin-"));
    try {
      await symlink(catalogPanelDir, resolve(bundle, "governance-policies"));
      await symlink(detailPanelDir, resolve(bundle, "governance-policy-detail"));
      await writeFile(
        resolve(bundle, "index.json"),
        JSON.stringify(["governance-policies", "governance-policy-detail"]),
      );
      const { panels, projections } = await readBuiltinProducts(bundle);

      expect(panels.has("builtin-product-governance-policies")).toBe(true);
      expect(panels.has("builtin-product-governance-policy-detail")).toBe(true);
      expect(projections.size).toBe(11);

      const listProjection = projections.get("builtin-product-7c2f4a19-5d8b-4e36-9a12-300000000001");
      expect(listProjection?.componentId).toBe("@ontomato/sdk:ObjectList");
      expect(listProjection?.operations?.deletePolicy).toMatchObject({
        operation: { kind: "PlatformOperation", id: DELETE_PERMISSION_POLICY },
        target: { row: true },
      });

      const bannerProjection = projections.get("builtin-product-7c2f4a19-5d8b-4e36-9a12-310000000005");
      expect(bannerProjection?.componentId).toBe("@ontomato/sdk:InfoBanner");

      const policyAccessProjection = projections.get("builtin-product-7c2f4a19-5d8b-4e36-9a12-310000000006");
      expect(policyAccessProjection?.componentId).toBe("@ontomato/sdk:PanelData");
      expect(Object.keys(policyAccessProjection?.operations ?? {}).sort()).toEqual([
        "grantEntries",
        "listPending",
        "previewEntryGrant",
        "previewEntryRevoke",
        "resolvePending",
        "revokeEntries",
      ]);

      const pendingProjection = projections.get("builtin-product-7c2f4a19-5d8b-4e36-9a12-300000000003");
      expect(pendingProjection?.componentId).toBe("@ontomato/sdk:PanelData");
      expect(Object.keys(pendingProjection?.operations ?? {})).toEqual(["listPendingSummary"]);
    } finally {
      await rm(bundle, { recursive: true, force: true });
    }

    // 7. permissions.json panelUses registration (catalog + headless detail entry, ordered between roles and organization)
    const permissionsApp = builtinApplicationSchema.parse(
      JSON.parse(
        readFileSync(
          resolve(repoRoot, "packages/data-engine-core/src/main/resources/applications/permissions.json"),
          "utf8",
        ),
      ),
    );
    const panelUses = permissionsApp.declaration.panelUses ?? [];
    const rolesIndex = panelUses.findIndex((use) => use.id === "permissions-roles");
    const policiesIndex = panelUses.findIndex((use) => use.id === "permissions-policies");
    const detailIndex = panelUses.findIndex((use) => use.id === "permissions-policy-detail");
    const orgIndex = panelUses.findIndex((use) => use.id === "permissions-organization");

    expect(rolesIndex).toBeGreaterThanOrEqual(0);
    expect(policiesIndex).toBeGreaterThan(rolesIndex);
    expect(detailIndex).toBeGreaterThan(policiesIndex);
    expect(orgIndex).toBeGreaterThan(detailIndex);

    const policiesUse = panelUses[policiesIndex]!;
    panelCheck.builtinApplicationPanelUseSchema.parse(policiesUse);
    expect(policiesUse).toMatchObject({
      id: "permissions-policies",
      pageKey: "permissions-policies",
      panelId: "builtin-product-governance-policies",
      path: "/permissions/policies",
    });
    for (const locale of REQUIRED_LOCALES) {
      expect(policiesUse.names?.[locale]?.trim().length).toBeGreaterThan(0);
      expect(policiesUse.descriptions?.[locale]?.trim().length).toBeGreaterThan(0);
    }

    const detailUse = panelUses[detailIndex]!;
    panelCheck.builtinApplicationPanelUseSchema.parse(detailUse);
    expect(detailUse).toMatchObject({
      id: "permissions-policy-detail",
      pageKey: "permissions-policy-detail",
      panelId: "builtin-product-governance-policy-detail",
      path: "/permissions/policies/detail",
    });
    // Detail entry intentionally omits `names` so it does not appear as a duplicate sidebar menu item
    expect(detailUse.inMenu).toBe(false);
  }, 30_000);

  it("object picker sends creation field names the owner recognizes", () => {
    const detailDesc = JSON.parse(readFileSync(resolve(detailPanelDir, "panel.json"), "utf8"));
    expect(detailDesc.manifest.members.objectPicker.data.options.params.field).toEqual({ state: "objectPickerField" });

    const productOptions = pickerKindOptionsFor({
      key: "product",
      kinds: [
        {
          kind: "PANEL",
          label: "Panel",
          field: "/panelGrants",
          fieldName: "panelGrants",
          verbs: ["USE", "EDIT", "CREATE"],
          creationField: "/createKinds",
        },
      ],
    });
    expect(
      productOptions
        .filter((option) => option.creationField)
        .map((option) => [option.creationField, option.value]),
    ).toEqual([["createKinds", "createKinds"]]);

    const capabilityOptions = pickerKindOptionsFor({
      key: "capability",
      kinds: [
        {
          kind: "TRIGGER",
          label: "Trigger",
          field: "/triggerGrants",
          fieldName: "triggerGrants",
          verbs: ["VIEW", "USE", "EDIT", "CREATE"],
          creationField: "/createCapabilityKinds",
        },
        {
          kind: "WORKFLOW",
          label: "Workflow",
          field: "/workflowGrants",
          fieldName: "workflowGrants",
          verbs: ["EDIT", "CREATE"],
          creationField: "/workflowCreate",
        },
      ],
    });
    expect(
      capabilityOptions
        .filter((option) => option.creationField)
        .map((option) => [option.creationField, option.value]),
    ).toEqual([
      ["createCapabilityKinds", "createCapabilityKinds"],
      ["workflowCreate", "workflowCreate"],
    ]);

    // On a restricted policy (e.g. default member policy where EDIT is disallowed), edit-only kinds
    // offer only "none" and are omitted from the picker while grantable kinds and creation kinds remain.
    const restrictedProductOptions = pickerKindOptionsFor(
      {
        key: "product",
        kinds: [
          { kind: "PANEL", label: "Panel", field: "/panelGrants", fieldName: "panelGrants", verbs: ["USE", "CREATE"], creationField: "/createKinds" },
          { kind: "APPLICATION", label: "Application", field: "/applicationGrants", fieldName: "applicationGrants", verbs: ["CREATE"], creationField: "/createKinds" },
        ],
      },
      [
        { path: "/panelGrants", readOnly: false, control: { options: [{ value: "none" }, { value: "use" }], rows: [] } },
        { path: "/applicationGrants", readOnly: true, control: { options: [{ value: "none" }], rows: [] } },
        { path: "/createKinds", readOnly: false, control: { options: [{ value: "PANEL" }, { value: "APPLICATION" }] } },
      ],
    );
    expect(restrictedProductOptions.map((option) => option.value)).toEqual(["panelGrants", "createKinds"]);

    const restrictedCapabilityOptions = pickerKindOptionsFor(
      {
        key: "capability",
        kinds: [
          { kind: "ACTION", label: "Action", field: "/actionGrants", fieldName: "actionGrants", verbs: ["EXECUTE", "CREATE"], creationField: "/createCapabilityKinds" },
          { kind: "WORKFLOW", label: "Workflow", field: "/workflowGrants", fieldName: "workflowGrants", verbs: ["CREATE"], creationField: "/workflowCreate" },
          { kind: "WRITE_FUNCTION", label: "Write Function", field: "/writeFunctionGrants", fieldName: "writeFunctionGrants", verbs: ["CREATE"], creationField: "/createCapabilityKinds" },
          { kind: "TRIGGER", label: "Trigger", field: "/triggerGrants", fieldName: "triggerGrants", verbs: ["USE", "CREATE"], creationField: "/createCapabilityKinds" },
        ],
      },
      [
        { path: "/actionGrants", readOnly: false },
        { path: "/workflowGrants", readOnly: true, control: { options: [{ value: "none" }], rows: [] } },
        { path: "/writeFunctionGrants", readOnly: true, control: { options: [{ value: "none" }], rows: [] } },
        { path: "/triggerGrants", readOnly: false, control: { options: [{ value: "none" }, { value: "use" }], rows: [] } },
        { path: "/createCapabilityKinds", readOnly: false },
        { path: "/workflowCreate", readOnly: false },
      ],
    );
    expect(restrictedCapabilityOptions.map((option) => option.value)).toEqual([
      "actionGrants",
      "triggerGrants",
      "createCapabilityKinds",
      "workflowCreate",
    ]);
  });
});
