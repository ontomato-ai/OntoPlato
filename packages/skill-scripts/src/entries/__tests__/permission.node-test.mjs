import assert from "node:assert/strict";
import test from "node:test";
import { apply } from "../permission.mjs";

function createMockRequest(state) {
  const saves = [];
  const request = async (route, body) => {
    if (route === "/platform/governance/policy-configuration/management-catalog") {
      return {
        groups: [
          {
            id: "workflow",
            label: "Workflow",
            operations: [
              { id: "workflow.save", label: "Save workflow" },
              { id: "workflow.read", label: "Read workflow" },
            ],
          },
        ],
      };
    }
    if (route === "/platform/governance/policy-configuration/action-catalog") {
      return [{ id: "act-approve", name: "Approve order", targetClass: "Order" }];
    }
    if (route === "/platform/governance/policies") {
      return { policies: state.policies };
    }
    if (route === "/role/getRoleInfoPage") {
      return { data: state.roles ?? [], totalPages: 1 };
    }
    if (route === "/platform/governance/role-policies") {
      return { rolePolicies: state.rolePolicies ?? [] };
    }
    if (route === "/panel/governance/policies/record") {
      const p = state.policies.find(item => item.id === body.id);
      return {
        fields: {
          sharedRoles: p.roles ?? [],
          isDomainMemberDefault: Boolean(p.domainWide),
        },
      };
    }
    if (route === "/platform/governance/policy-configuration/management") {
      return [...(state.managementByPolicy[body.policyId] ?? [])];
    }
    if (route === "/platform/governance/policy-configuration/objects") {
      return structuredClone(state.objectsByPolicy[body.policyId] ?? []);
    }
    if (route === "/panel/governance/policies/save") {
      saves.push(structuredClone(body));
      if ("allManagementOperations" in body || "managementOperations" in body) {
        state.managementByPolicy[body.id] = body.allManagementOperations === true
          ? ["*"]
          : [...(body.managementOperations ?? [])];
      }
      if ("actionGrants" in body) {
        const others = (state.objectsByPolicy[body.id] ?? []).filter(
          g => !(g.target.kind === "ACTION" && g.verb === "EXECUTE"),
        );
        const added = body.actionGrants.map(g => ({
          target: { kind: "ACTION", id: g.actionId },
          verb: "EXECUTE",
          scope: { kind: g.scopeKind, ...(g.className ? { className: g.className } : {}), ...(g.field ? { field: g.field } : {}) },
        }));
        state.objectsByPolicy[body.id] = [...others, ...added];
      }
      if ("actionEditGrants" in body) {
        const others = (state.objectsByPolicy[body.id] ?? []).filter(
          g => !(g.target.kind === "ACTION" && g.verb === "EDIT"),
        );
        const added = Object.entries(body.actionEditGrants)
          .filter(([, tier]) => tier === "edit")
          .map(([actionId]) => ({ target: { kind: "ACTION", id: actionId }, verb: "EDIT", scope: null }));
        state.objectsByPolicy[body.id] = [...others, ...added];
      }
      return { id: body.id };
    }
    throw new Error(`Unexpected route: ${route}`);
  };
  return { request, saves };
}

test("revoking a concrete management operation never touches or clears a wildcard-only (*) policy", async () => {
  const state = {
    policies: [{ id: "p-mgmt-wildcard", name: "Admin Mgmt", type: 1, roles: [{ primaryKey: "r-ops", label: "Ops" }] }],
    managementByPolicy: { "p-mgmt-wildcard": ["*"] },
    objectsByPolicy: {},
  };
  const { request, saves } = createMockRequest(state);

  const result = await apply(request, "revoke", { policy: "p-mgmt-wildcard", operation: "workflow.save" });
  assert.deepEqual(saves, []);
  assert.deepEqual(state.managementByPolicy["p-mgmt-wildcard"], ["*"]);
  assert.deepEqual(result.changedPolicies, []);
  assert.equal(result.stillEffective, true);
  assert.match(result.wildcardNotice, /--operation "\*"/);
});

test("revoking a concrete Action on a policy holding both exact and wildcard grants removes only the exact row without read-back failure", async () => {
  const state = {
    policies: [{ id: "p-obj", name: "Ops Obj", type: 3, roles: [{ primaryKey: "r-ops", label: "Ops" }] }],
    managementByPolicy: {},
    objectsByPolicy: {
      "p-obj": [
        { target: { kind: "ACTION", id: "*" }, verb: "EXECUTE", scope: { kind: "all" } },
        { target: { kind: "ACTION", id: "act-approve" }, verb: "EXECUTE", scope: { kind: "all" } },
      ],
    },
  };
  const { request, saves } = createMockRequest(state);

  const result = await apply(request, "revoke", {
    policy: "p-obj",
    action: "act-approve",
    scope: "all",
  });
  assert.equal(saves.length, 1);
  assert.deepEqual(result.changedPolicies, ["p-obj"]);
  assert.deepEqual(state.objectsByPolicy["p-obj"], [
    { target: { kind: "ACTION", id: "*" }, verb: "EXECUTE", scope: { kind: "all" } },
  ]);
  assert.equal(result.stillEffective, true);
  assert.match(result.wildcardNotice, /--action "\*"/);
});

test("explicitly revoking --operation '*' clears the management wildcard", async () => {
  const state = {
    policies: [{ id: "p-mgmt-wildcard", name: "Admin Mgmt", type: 1, roles: [] }],
    managementByPolicy: { "p-mgmt-wildcard": ["*"] },
    objectsByPolicy: {},
  };
  const { request, saves } = createMockRequest(state);

  const result = await apply(request, "revoke", { policy: "p-mgmt-wildcard", operation: "*" });
  assert.deepEqual(saves, [{ id: "p-mgmt-wildcard", allManagementOperations: false, managementOperations: [] }]);
  assert.deepEqual(state.managementByPolicy["p-mgmt-wildcard"], []);
  assert.deepEqual(result.changedPolicies, ["p-mgmt-wildcard"]);
  assert.equal(result.stillEffective, undefined);
});

test("revoking one concrete operation from a mixed management policy [*, opA, opB] preserves * and opB and reports stillEffective", async () => {
  const state = {
    policies: [{ id: "p-mgmt-mixed", name: "Mixed Mgmt", type: 1, roles: [{ primaryKey: "r-ops", label: "Ops" }] }],
    managementByPolicy: { "p-mgmt-mixed": ["*", "workflow.save", "workflow.read"] },
    objectsByPolicy: {},
  };
  const { request, saves } = createMockRequest(state);

  const result = await apply(request, "revoke", { policy: "p-mgmt-mixed", operation: "workflow.save" });
  assert.deepEqual(saves, [{ id: "p-mgmt-mixed", managementOperations: ["*", "workflow.read"] }]);
  assert.deepEqual(state.managementByPolicy["p-mgmt-mixed"], ["*", "workflow.read"]);
  assert.deepEqual(result.changedPolicies, ["p-mgmt-mixed"]);
  assert.equal(result.stillEffective, true);
  assert.match(result.wildcardNotice, /--operation "\*"/);
});

test("revoking a narrower self_organization Action grant while ACTION:* EXECUTE(ALL) remains active removes only the exact row and reports stillEffective", async () => {
  const state = {
    policies: [{ id: "p-obj-narrow", name: "Ops Obj Narrow", type: 3, roles: [{ primaryKey: "r-ops", label: "Ops" }] }],
    managementByPolicy: {},
    objectsByPolicy: {
      "p-obj-narrow": [
        { target: { kind: "ACTION", id: "*" }, verb: "EXECUTE", scope: { kind: "all" } },
        { target: { kind: "ACTION", id: "act-approve" }, verb: "EXECUTE", scope: { kind: "self_organization", field: "department" } },
      ],
    },
  };
  const { request, saves } = createMockRequest(state);

  const result = await apply(request, "revoke", {
    policy: "p-obj-narrow",
    action: "act-approve",
    scope: "self_organization",
    field: "department",
  });
  assert.equal(saves.length, 1);
  assert.deepEqual(result.changedPolicies, ["p-obj-narrow"]);
  assert.deepEqual(state.objectsByPolicy["p-obj-narrow"], [
    { target: { kind: "ACTION", id: "*" }, verb: "EXECUTE", scope: { kind: "all" } },
  ]);
  assert.equal(result.stillEffective, true);
  assert.match(result.wildcardNotice, /--action "\*"/);
});

test("revoking by role removes only the exclusive policy grant while reporting stillEffective when a skipped shared policy still holds [*, opA]", async () => {
  const state = {
    roles: [
      { id: "r-everyone", roleName: "Everyone", roleType: 2 },
      { id: "r-ops", roleName: "Ops", roleType: 3 },
      { id: "r-sales", roleName: "Sales", roleType: 3 },
    ],
    rolePolicies: [
      { roleId: "r-ops", policyId: "p-ops-only" },
      { roleId: "r-ops", policyId: "p-shared-mixed" },
      { roleId: "r-sales", policyId: "p-shared-mixed" },
    ],
    policies: [
      { id: "p-ops-only", name: "Ops Only", type: 1, roles: [{ primaryKey: "r-ops", label: "Ops" }] },
      {
        id: "p-shared-mixed",
        name: "Shared Mixed",
        type: 1,
        roles: [{ primaryKey: "r-ops", label: "Ops" }, { primaryKey: "r-sales", label: "Sales" }],
      },
    ],
    managementByPolicy: {
      "p-ops-only": ["workflow.save"],
      "p-shared-mixed": ["*", "workflow.save"],
    },
    objectsByPolicy: {},
  };
  const { request, saves } = createMockRequest(state);

  const result = await apply(request, "revoke", { role: "Ops", operation: "workflow.save" });
  assert.deepEqual(saves, [{ id: "p-ops-only", managementOperations: [] }]);
  assert.deepEqual(state.managementByPolicy["p-ops-only"], []);
  assert.deepEqual(state.managementByPolicy["p-shared-mixed"], ["*", "workflow.save"]);
  assert.deepEqual(result.changedPolicies, ["p-ops-only"]);
  assert.equal(result.stillEffective, true);
  assert.match(result.wildcardNotice, /--operation "\*"/);
  assert.match(result.wildcardNotice, /p-shared-mixed/);
});
