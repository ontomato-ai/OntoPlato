import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { z } from "zod";
import { awaitsInputs, readParams } from "../../../../../apps-sdk/src/panel/read-params";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { builtinApplicationSchema } from "@ontomato/contracts/platform-identity";
import {
  ADD_ORG_UNIT_MEMBER,
  DELETE_ORG_POSITION,
  DELETE_ORG_UNIT,
  ORG_GRANT,
  ORG_MEMBERSHIP,
  ORG_POSITION,
  ORG_UNIT,
  REMOVE_ORG_MEMBERSHIP,
  SET_ORG_MEMBERSHIP_LOCKED,
  USER,
} from "@ontomato/contracts/platform-object-types";

const repoRoot = resolve(__dirname, "../../../../../..");
const panelDir = resolve(
  repoRoot,
  "packages/platform-admin/resources/builtin-panels/governance-organization",
);

const REQUIRED_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"] as const;

describe("governance-organization built-in panel contract & packaging", () => {
  it("passes checkBuiltinPanelSource, projection expansion, reference checks, multi-locale parity, and avoids usePanelData", async () => {
    const { checkBuiltinPanelSource } = await import(
      resolve(repoRoot, "skills/en/ontoplato-app-builder/scripts/panel-check.mjs")
    );
    const { components } = await import(resolve(repoRoot, "packages/apps-sdk/src/catalogue.ts"));
    const { platformTypeEntries } = await import(
      resolve(repoRoot, "packages/workbench-server/src/services/product-panels/type-table.ts")
    );
    const { validateProjectionComponent } = await import(
      resolve(repoRoot, "packages/workbench-server/src/services/product-panels/component-catalogue.ts")
    );
    const { validateBuiltinProductReferences } = await import(
      resolve(repoRoot, "packages/workbench-server/src/services/product-panels/references.ts")
    );

    const typeMap = platformTypeEntries();
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations
        .filter((operation: { effect: string; target: { source: string } }) =>
          operation.effect === "read" && operation.target.source === "draft",
        )
        .map((operation: { id: string }) => operation.id),
    );

    // Confirm owner contracts exist in the platform type table
    expect(typeMap.get(ORG_UNIT)?.operations?.map((op: { id: string }) => op.id)).toEqual(
      expect.arrayContaining([`${ORG_UNIT}.save`, DELETE_ORG_UNIT, ADD_ORG_UNIT_MEMBER]),
    );
    expect(typeMap.get(ORG_MEMBERSHIP)?.operations?.map((op: { id: string }) => op.id)).toEqual(
      expect.arrayContaining([SET_ORG_MEMBERSHIP_LOCKED, REMOVE_ORG_MEMBERSHIP]),
    );
    expect(typeMap.get(ORG_POSITION)?.operations?.map((op: { id: string }) => op.id)).toEqual(
      expect.arrayContaining([`${ORG_POSITION}.save`, DELETE_ORG_POSITION]),
    );
    expect(typeMap.get(ORG_GRANT)?.operations?.map((op: { id: string }) => op.id)).toContain(`${ORG_GRANT}.save`);
    expect(Object.keys(typeMap.get(USER)?.reads ?? {})).toEqual(
      expect.arrayContaining([
        "effectivePermissions",
        "effectiveOrgShares",
        "effectiveManagementOperations",
        "effectiveSubjectDataPermissions",
        "effectiveManagedDataPermissions",
        "effectiveDataPermissions",
      ]),
    );

    // 1. Official Skill v1.5.2 built-in panel source check
    const checkResult = await checkBuiltinPanelSource(panelDir, { ...panelCheck, draftReadOperationIds });
    expect(checkResult.panelId).toBe("builtin-product-governance-organization");

    // 2. Source discipline: zero usePanelData/PanelData, zero top-level :inputs, container-driven responsive CSS
    const reg = JSON.parse(readFileSync(resolve(panelDir, "registration.json"), "utf8"));
    const desc = JSON.parse(readFileSync(resolve(panelDir, "panel.json"), "utf8"));
    const html = readFileSync(resolve(panelDir, "panel.html"), "utf8");
    const mod = readFileSync(resolve(panelDir, "panel.mjs"), "utf8");
    const recipes = readFileSync(resolve(panelDir, "recipes.md"), "utf8");

    expect(mod).not.toContain("usePanelData");
    expect(html).not.toContain("PanelData");
    expect(html).not.toMatch(/<projection\b[^>]*:inputs\b/);
    expect(html).toContain("@container org-shell");
    expect(html).not.toContain("@media");
    expect(html).not.toContain("<sdk-tabs");
    expect(html).toContain(':before-close="handleUnitDialogClose"');
    expect(html).toContain(':before-close="handlePositionDialogClose"');
    expect(html).toContain(':before-close="handleGrantDialogClose"');
    expect(html).toContain(':close-on-click-modal="!unitSaving"');
    expect(html).toContain(':close-on-click-modal="!positionSaving"');
    expect(html).toContain(':close-on-click-modal="!grantSaving"');
    expect(html).not.toMatch(/<page-header\b[^>]*>(?:(?!<\/page-header>)[\s\S])*<template #actions>/);
    expect(html).toContain('icon="pencil"');
    expect(html).toContain('icon="trash-2"');
    expect(html).toContain('#cell-user=');
    expect(html).toContain('#cell-positions=');
    expect(html).toContain('#cell-rowFilter=');
    expect(html).toContain('#cell-columnDetails=');
    expect(desc.manifest.members.orgPath).toBeUndefined();
    expect(desc.manifest.members.membersList.config.columns.map((c: { key: string }) => c.key)).toEqual([
      "user",
      "positions",
    ]);
    expect(desc.manifest.members.positionsList.config.columns[0].subtitleKey).toBeUndefined();
    expect(desc.manifest.members.inheritedGrantsList).toBeUndefined();
    expect(desc.manifest.members.unitsList.component).toBe("ObjectTree");
    expect(desc.manifest.members.unitsList.config.parentField).toBe("parentId");
    expect(desc.manifest.members.unitsList.config.searchable).toBe(true);
    expect(desc.manifest.state.createParentId).toEqual({
      type: { kind: "scalar", type: "string" },
      default: "",
    });
    expect(desc.manifest.members.createUnitForm.data.createForm).toEqual({
      read: "createForm",
      params: { parentId: { state: "createParentId" } },
    });
    expect(desc.manifest.members.commonGrantsList.config.columns[0].key).toBe("recipientDisplay");
    expect(desc.manifest.members.commonGrantsList.config.rowActions.items.every((item: { when?: { field: string; equals: boolean } }) => item.when?.field === "inherited" && item.when?.equals === false)).toBe(true);
    expect(html).toContain("<two-pane-layout");
    expect(html).toContain('class="org-tablist" role="tablist"');
    expect(html).not.toContain("#cell-path");
    expect(html).not.toContain("sdk-operation-unavailable");
    expect(desc.manifest.members.addMemberSubmit.config.labelKey).toBe("common.save");
    expect(mod).not.toContain("window.innerWidth");
    expect(recipes.trim().length).toBeGreaterThan(100);

    // 2b. Effective permissions summary aligned with bordered compact view & 5 sub-reads
    expect(desc.manifest.members.userEffectivePermissions.config.bordered).toBe(true);
    const summaryFields = desc.manifest.members.userEffectivePermissions.config.fields as string[];
    expect(summaryFields).toEqual([
      "effectiveRoles",
      "directRoles",
      "organizationRoleGrants",
      "organizationPaths",
      "positionPaths",
      "entryPermissions",
      "objectPermissions",
      "sourceExplanation",
    ]);
    for (const legacyField of [
      "menuPermissions",
      "apiPermissions",
      "organizationShares",
      "subjectDataPermission",
      "managedOrganizationDataPermission",
      "effectiveDataPermission",
      "directRoleCount",
      "orgRoleGrantCount",
      "effectiveRoleCount",
      "entryPermissionCount",
      "managementOperationCount",
      "orgShareCount",
      "subjectDataFullAccess",
      "managedOrgDataFullAccess",
      "effectiveDataFullAccess",
    ]) {
      expect(summaryFields).not.toContain(legacyField);
    }
    expect(desc.manifest.members.userEffectiveOrgShares.id).toBe("builtin-product-9a4e6c12-3f7b-4d28-8e15-100000000020");
    expect(desc.manifest.members.userEffectiveManagementOperations.id).toBe("builtin-product-9a4e6c12-3f7b-4d28-8e15-100000000021");
    expect(desc.manifest.members.userEffectiveDataPermissions.id).toBe("builtin-product-9a4e6c12-3f7b-4d28-8e15-100000000022");
    expect(desc.manifest.members.userEffectiveSubjectDataPermissions.id).toBe(
      "builtin-product-9a4e6c12-3f7b-4d28-8e15-100000000023",
    );
    expect(desc.manifest.members.userEffectiveManagedDataPermissions.id).toBe(
      "builtin-product-9a4e6c12-3f7b-4d28-8e15-100000000024",
    );

    // 3. deepLink discipline: only view-restoration states (selectedOrg, tab) carry deepLink: true
    expect(desc.manifest.state.permissionTab).toBeDefined();
    expect(desc.manifest.state.permissionTab.deepLink).toBeUndefined();
    expect(desc.manifest.state.permissionDataScope).toBeDefined();
    expect(desc.manifest.state.permissionDataScope.deepLink).toBeUndefined();
    const deepLinkStates = Object.entries(desc.manifest.state)
      .filter(([, def]) => Boolean((def as { deepLink?: boolean }).deepLink))
      .map(([key]) => key)
      .sort();
    expect(deepLinkStates).toEqual(["selectedOrg", "tab", "treeSearch"]);

    // 4. Multi-locale parity across all 8 platform languages
    const messages = desc.content.messages as Record<string, Record<string, string>>;
    const baseKeys = Object.keys(messages.en).sort();
    expect(baseKeys.length).toBeGreaterThan(20);
    for (const locale of REQUIRED_LOCALES) {
      expect(messages[locale], `missing locale ${locale}`).toBeDefined();
      expect(Object.keys(messages[locale]!).sort()).toEqual(baseKeys);
      for (const [k, v] of Object.entries(messages[locale]!)) {
        expect(v.trim().length, `empty message ${locale}.${k}`).toBeGreaterThan(0);
      }
    }

    // 5. Full projection expansion & reference validation against real SDK catalogue & type table
    const typeTable = {
      objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(typeMap)),
    };
    const catalogueMap = new Map(
      components.map((component: { module: string; componentId: string }) => {
        const pkg = component.module.split("/", component.module.startsWith("@") ? 2 : 1).join("/");
        return [`${pkg}:${component.componentId}`, component];
      }),
    );
    const readCatalogue = async () => ({ version: "1.5.2", digest: "test", components: catalogueMap });

    const { state, members, ...decl } = desc.manifest;
    const projections = new Map<string, ReturnType<typeof panelCheck.builtinProductProjectionInputSchema.parse>>();
    const placements = Object.fromEntries(
      Object.entries(members).map(([member, def]) => {
        const typed = def as { id: string; component: string; name?: string; description?: string };
        expect(typed.component).not.toBe("PanelData");
        const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
          state,
          components: [...catalogueMap.values()] as never,
          typeTable,
        });
        projections.set(
          typed.id,
          panelCheck.builtinProductProjectionInputSchema.parse({
            ...projection,
            visibility: "platform",
            name: typed.name ?? member,
            description: typed.description ?? member,
          }),
        );
        return [member, { ...placement, target: { projectionId: typed.id } }];
      }),
    );

    const { id, input } = reg.panels[0];
    const panels = new Map([
      [
        id,
        panelCheck.builtinProductPanelInputSchema.parse({
          ...input,
          visibility: "platform",
          manifest: { ...decl, state, members: placements },
          content: { ...desc.content, html, module: mod },
        }),
      ],
    ]);

    for (const [projId, proj] of projections) {
      await validateProjectionComponent(projId, proj, readCatalogue as never);
    }
    await validateBuiltinProductReferences(panels, projections, readCatalogue as never);

    const createProjection = projections.get(desc.manifest.members.createUnitForm.id)!;
    const createData = createProjection.data.createForm;
    const createPlacement = placements.createUnitForm;
    expect(awaitsInputs(createProjection as never, createData as never, createPlacement as never, { parentId: "" }, {})).toBe(false);
    expect(readParams(createProjection as never, createData as never, createPlacement as never, { parentId: "" }, {}).values)
      .toMatchObject({ parentId: "" });

    // 6. Verify permissions.json panelUses registration
    const permissionsApp = builtinApplicationSchema.parse(
      JSON.parse(
        readFileSync(
          resolve(repoRoot, "packages/data-engine-core/src/main/resources/applications/permissions.json"),
          "utf8",
        ),
      ),
    );
    const orgUse = permissionsApp.declaration.panelUses?.find((use) => use.id === "permissions-organization");
    expect(orgUse).toBeDefined();
    const parsedOrgUse = panelCheck.builtinApplicationPanelUseSchema.parse(orgUse);
    expect(parsedOrgUse).toMatchObject({
      id: "permissions-organization",
      pageKey: "permissions-organization",
      panelId: "builtin-product-governance-organization",
      path: "/permissions/organization",
    });
    expect(panels.has(parsedOrgUse.panelId)).toBe(true);
    for (const locale of REQUIRED_LOCALES) {
      expect(orgUse!.names?.[locale]?.trim().length).toBeGreaterThan(0);
      expect(orgUse!.descriptions?.[locale]?.trim().length).toBeGreaterThan(0);
    }
  }, 30_000);
});
