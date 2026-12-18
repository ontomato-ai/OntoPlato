import { afterEach, describe, expect, it } from "vitest";
import { enableAutoUnmount, mount } from "@vue/test-utils";
import EffectivePermissionsView from "../../../../../packages/apps-sdk/src/base/EffectivePermissionsView.vue";
import { workbenchI18n } from "@ontomato/platform-core/i18n";

enableAutoUnmount(afterEach);

describe("EffectivePermissionsView", () => {
  it("renders bordered descriptions with role grants, indented shares, entry and object permissions, searchable operations, and data tabs", async () => {
    const wrapper = mount(EffectivePermissionsView, {
      props: {
        record: {
          fields: {
            directRoles: [{ label: "Analyst" }],
            organizationRoleGrants: ["Dept Manager — Engineering / Platform"],
            entryPermissions: ["Governance / Members"],
            objectPermissions: ["Workflow / Weekly review"],
            managementOperationCount: 2,
          },
        },
        orgShares: [
          {
            id: "share-1",
            fields: {
              shareScope: "Self subtree",
              recipient: "Position: Tech Lead",
              shareBase: "HQ / R&D",
              coveredOrganizations: ["HQ / R&D", "HQ / R&D / Platform"],
              coveredUsers: 12,
              roleContributions: [
                'Reporter (3 contributors) — Order — {"op":"eq","field":"region","value":"CN"} · Invoice — All rows',
              ],
            },
          },
        ],
        managementOperations: [
          {
            id: "workflow.save",
            fields: {
              id: "workflow.save",
              name: "Save workflow",
              groupLabel: "Workflow",
              accessLabel: "Change",
              sources: ["Ops Role → Admin Policy"],
            },
          },
          {
            id: "audit.logs.read",
            fields: {
              id: "audit.logs.read",
              name: "View audit logs",
              groupLabel: "Audit Logs",
              accessLabel: "View",
              sources: ["Auditor → Read Policy"],
            },
          },
        ],
        subjectData: [
          { id: "no-rules", fields: { fullData: false, coverage: "No rules" } },
        ],
        managedData: [],
        effectiveData: [
          {
            id: "Order",
            fields: {
              className: "Order",
              classLabel: "Sales Order",
              fullData: false,
              rowFilter: ['{"field":"region","op":"eq","value":"CN"}'],
              columnDetails: [
                "Amount (amount) · 1 — Visible",
                "Region (region) · 2 — Group only",
                "Secret (secret) · 0 — No access",
              ],
            },
          },
        ],
      },
      global: { plugins: [workbenchI18n()] },
    });

    // Direct roles and organization role grants.
    expect(wrapper.text()).toContain("Analyst");
    expect(wrapper.text()).toContain("Dept Manager");
    expect(wrapper.text()).toContain("Engineering / Platform");

    // Indented shared data sources with row rule popover trigger.
    expect(wrapper.text()).toContain("Self subtree");
    expect(wrapper.text()).toContain("HQ / R&D / Platform");
    expect(wrapper.text()).toContain("Reporter");
    expect(wrapper.text()).toContain("Order · Rule 1");

    // Entry and object grants appear in the permissions summary.
    const targets = wrapper.get(".sdk-epv-menu-group");
    expect(targets.text()).toContain("Governance / Members");
    expect(targets.text()).toContain("Workflow / Weekly review");

    // Collapsible searchable per-operation interface permissions with group, access, and sources.
    expect(wrapper.text()).toContain("2 interface operations");
    expect(wrapper.find(".sdk-epv-api-list").exists()).toBe(false);
    const expandBtn = wrapper.findAll("button").find(btn => btn.text().trim() === "Expand")!;
    await expandBtn.trigger("click");
    expect(wrapper.findAll(".sdk-epv-api-row")).toHaveLength(2);
    expect(wrapper.text()).toContain("Ops Role → Admin Policy");
    await wrapper.get(".sdk-epv-api-search input").setValue("workflow");
    expect(wrapper.findAll(".sdk-epv-api-row")).toHaveLength(1);
    expect(wrapper.get(".sdk-epv-api-row").text()).toContain("Change");
    expect(wrapper.get(".sdk-epv-api-row").text()).toContain("Workflow");
    expect(wrapper.get(".sdk-epv-api-row").text()).toContain("Save workflow");

    // Data permission tabs: effective tab shows visible + group-only tags and skips no-access column.
    expect(wrapper.text()).toContain("Sales Order");
    expect(wrapper.text()).toContain("Amount (amount)");
    expect(wrapper.text()).toContain("Region (region) · Group only");
    expect(wrapper.text()).not.toContain("Secret (secret)");
  });

  it("renders allManagementOperations, wildcardObjectGrants, and wildcardSources badges", async () => {
    const wrapper = mount(EffectivePermissionsView, {
      props: {
        record: {
          fieldLabels: {
            allManagementOperations: "All management operations (including future operations)",
            wildcardObjectGrants: "Granted by a wildcard policy",
          },
          fields: {
            directRoles: [{ label: "Admin" }],
            allManagementOperations: true,
            managementOperationCount: 42,
            wildcardObjectGrants: {
              kind: "json",
              value: [
                { kind: "ENTRY", targetKey: "*", verb: "ENTER" },
                { kind: "PANEL", targetKey: "*", verb: "EDIT" },
              ],
            },
          },
        },
        managementOperations: [
          {
            id: "workflow.save",
            fields: {
              id: "workflow.save",
              name: "Save workflow",
              groupLabel: "Workflow",
              accessLabel: "Change",
              sources: ["Admin → Admin Management"],
              wildcardSources: {
                kind: "json",
                value: [
                  { policyId: "p-admin-mgmt", roleId: "r-admin", targetKey: "*", label: "Granted by a wildcard policy" },
                ],
              },
            },
          },
        ],
      },
      global: { plugins: [workbenchI18n()] },
    });

    expect(wrapper.get("[data-wildcard-management]").text()).toContain("All management operations");
    const wildcardTags = wrapper.findAll("[data-wildcard-object-grant]");
    expect(wildcardTags.map(tag => tag.text())).toEqual([
      "ENTRY · * · ENTER",
      "PANEL · * · EDIT",
    ]);

    const expandBtn = wrapper.findAll("button").find(btn => btn.text().trim() === "Expand")!;
    await expandBtn.trigger("click");
    expect(wrapper.get("[data-api-wildcard-source]").text()).toContain("Granted by a wildcard policy (*)");
  });
});
