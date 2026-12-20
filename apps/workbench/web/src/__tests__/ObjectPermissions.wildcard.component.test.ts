import { afterEach, describe, expect, it } from "vitest";
import { enableAutoUnmount, mount } from "@vue/test-utils";
import type { ObjectPermissionDetail } from "@ontomato/contracts/object-policy-access";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import ObjectPermissions from "../../../../../packages/apps-sdk/src/base/ObjectPermissions.vue";

enableAutoUnmount(afterEach);

function baseDetail(overrides: Partial<ObjectPermissionDetail> = {}): ObjectPermissionDetail {
  return {
    kind: "PANEL",
    kindLabel: "Panel",
    id: "panel-sales",
    name: "Sales Panel",
    canManage: true,
    kindDescriptor: {
      kind: "PANEL",
      label: "Panel",
      levels: [
        { id: "USE", label: "Use" },
        { id: "EDIT", label: "Edit" },
      ],
      action: false,
      supportsDomainWide: true,
    },
    scopes: [{ id: "all", label: "All" }],
    labels: {
      colAudience: "Audience",
      colPermission: "Permission",
      colImpact: "Impact",
      colActions: "Actions",
      domainWide: "Everyone in domain",
      notOpen: "Not open",
      author: "Authors",
      creator: "Creator",
      coauthors: "Coauthors",
      noCoauthors: "None",
      authorAutomatic: "Automatic",
      manageCoauthors: "Manage coauthors",
      policy: "Policy",
      remove: "Remove",
      addToPolicy: "Add to policy",
      noRoles: "No roles",
      peopleCount: "{count} people",
      allPeopleCount: "All {count} people",
      wildcardSource: "Granted by a wildcard policy",
    },
    domainWide: {
      supported: true,
      enabled: false,
      levelLabel: "Not open",
      affectedUserCount: 0,
      grantSources: [],
    },
    authorRow: {
      authors: [{ id: "u-1", name: "Alice" }],
      owner: { id: "u-1", name: "Alice" },
      coauthors: [{ id: "u-2", name: "Bob" }],
      canEditCoauthors: true,
      levelLabel: "Edit",
      userCount: 2,
    },
    policies: [],
    candidatePolicies: [],
    ...overrides,
  };
}

describe("ObjectPermissions wildcard grant sources", () => {
  it("shows wildcard source badges, blocks revoking wildcard-only grants, allows removing exact rows, and keeps coauthor controls", async () => {
    const wrapper = mount(ObjectPermissions, {
      props: {
        detail: baseDetail({
          policies: [
            {
              policyId: "p-wildcard-only",
              policyName: "Admin Object Policy",
              level: "EDIT",
              levelLabel: "Edit",
              roles: [{ id: "r-admin", name: "Admin" }],
              affectedUserCount: 2,
              entries: [],
              grantSources: [{ targetKey: "*", verb: "EDIT", readOnly: true, covered: false }],
            },
            {
              policyId: "p-mixed",
              policyName: "Ops Policy",
              level: "EDIT",
              levelLabel: "Edit",
              roles: [{ id: "r-ops", name: "Ops" }],
              affectedUserCount: 4,
              entries: [],
              grantSources: [
                { targetKey: "*", verb: "EDIT", readOnly: true, covered: false },
                { targetKey: "panel-sales", verb: "USE", readOnly: false, covered: true },
              ],
            },
            {
              policyId: "p-exact",
              policyName: "Sales Policy",
              level: "USE",
              levelLabel: "Use",
              roles: [{ id: "r-sales", name: "Sales" }],
              affectedUserCount: 6,
              entries: [],
              grantSources: [{ targetKey: "panel-sales", verb: "USE", readOnly: false, covered: false }],
            },
          ],
        }),
      },
      global: { plugins: [workbenchI18n()] },
    });

    const rows = wrapper.findAll("tbody tr");
    // Row 0: domainWide, Row 1: authorRow, Row 2: p-wildcard-only, Row 3: p-mixed, Row 4: p-exact
    expect(rows).toHaveLength(5);

    // Coauthor management preserved.
    expect(rows[1]!.text()).toContain("Alice");
    expect(rows[1]!.text()).toContain("Bob");
    expect(rows[1]!.text()).toContain("Manage coauthors");

    // Wildcard-only policy shows wildcard badge and has NO remove button.
    expect(rows[2]!.get("[data-policy-wildcard-source]").text()).toBe("Granted by a wildcard policy");
    expect(rows[2]!.find("[data-remove-policy-grant]").exists()).toBe(false);

    // Mixed policy shows wildcard badge + covered exact hint + remove button for exact row.
    expect(rows[3]!.get("[data-policy-wildcard-source]").text()).toBe("Granted by a wildcard policy");
    expect(rows[3]!.get("[data-policy-covered-hint]").text()).toContain("Granted by a wildcard policy");
    expect(rows[3]!.find("[data-remove-policy-grant]").exists()).toBe(true);

    // Exact policy has normal tier controls and remove button without wildcard badge.
    expect(rows[4]!.find("[data-policy-wildcard-source]").exists()).toBe(false);
    await rows[4]!.get("[data-remove-policy-grant]").trigger("click");
    expect(wrapper.emitted("change")?.[0]).toEqual([
      { kind: "PANEL", id: "panel-sales", action: "removePolicyGrant", policyId: "p-exact" },
    ]);
  });

  it("updates only the toggled action verb without wiping inactive exact EXECUTE and allows revoking inactive exact domain-wide EXECUTE", async () => {
    const wrapper = mount(ObjectPermissions, {
      props: {
        detail: baseDetail({
          kind: "ACTION",
          kindLabel: "Action",
          id: "act-unused",
          name: "Unused Action",
          kindDescriptor: {
            kind: "ACTION",
            label: "Action",
            levels: [],
            action: true,
            supportsDomainWide: true,
          },
          labels: {
            ...baseDetail().labels,
            actionExecuteLabel: "Execute",
            actionEditLabel: "Edit",
          },
          domainWide: {
            supported: true,
            enabled: false,
            levelLabel: "Not open",
            affectedUserCount: 0,
            grantSources: [{ targetKey: "act-unused", verb: "EXECUTE", scope: { kind: "all" }, readOnly: false, covered: false }],
          },
          policies: [
            {
              policyId: "p-unused-action",
              policyName: "Action Editors",
              level: null,
              levelLabel: "Edit",
              execute: false,
              edit: true,
              roles: [{ id: "r-ed", name: "Editor" }],
              affectedUserCount: 1,
              entries: [],
              grantSources: [
                { targetKey: "act-unused", verb: "EXECUTE", scope: { kind: "all" }, readOnly: false, covered: false },
                { targetKey: "act-unused", verb: "EDIT", readOnly: false, covered: false },
              ],
            },
          ],
        }),
      },
      global: { plugins: [workbenchI18n()] },
    });

    const rows = wrapper.findAll("tbody tr");
    // Row 0: domainWide — clicking Not open still dispatches setDomainWide(false) because an exact grantSource remains.
    const notOpenBtn = rows[0]!.findAll("button").find((btn) => btn.text().trim() === "Not open");
    expect(notOpenBtn).toBeDefined();
    await notOpenBtn!.trigger("click");
    expect(wrapper.emitted("change")?.[0]).toEqual([
      { kind: "ACTION", id: "act-unused", action: "setDomainWide", enabled: false },
    ]);

    // Row 2: policy — unchecking Edit dispatches setPolicyGrant({ edit: false }) rather than removePolicyGrant.
    const checkboxes = rows[2]!.findAll("input[type='checkbox']");
    expect(checkboxes).toHaveLength(2);
    await checkboxes[1]!.setValue(false);
    expect(wrapper.emitted("change")?.[1]).toEqual([
      { kind: "ACTION", id: "act-unused", action: "setPolicyGrant", policyId: "p-unused-action", edit: false },
    ]);
  });
});
