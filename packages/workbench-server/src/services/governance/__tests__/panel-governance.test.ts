import { describe, expect, it, vi } from "vitest";

vi.mock("../../assistant/skills", () => ({}));
const policyAccessMocks = vi.hoisted(() => ({
  computePolicyEntryCompanionChanges: vi.fn(async () => ({ add: [], remove: [] })),
}));
vi.mock("../policy-access", async original => ({
  ...(await original<typeof import("../policy-access")>()),
  computePolicyEntryCompanionChanges: policyAccessMocks.computePolicyEntryCompanionChanges,
}));
import {
  ADD_ORG_UNIT_MEMBER,
  ADD_ROLE_MEMBERS,
  ADD_ROLE_POLICIES,
  ADD_USER_MEMBER,
  DELETE_ORG_GRANT,
  DELETE_ORG_POSITION,
  DELETE_ORG_UNIT,
  DELETE_PERMISSION_POLICY,
  DELETE_PERMISSION_ATTRIBUTE,
  DELETE_ROLE,
  FILL_POLICY_ENTRY_GAPS,
  ISSUE_USER_API_KEY_BATCH,
  ORG_GRANT,
  ORG_MEMBERSHIP,
  ORG_POSITION,
  ORG_UNIT,
  PERMISSION_POLICY,
  REMOVE_ORG_MEMBERSHIP,
  REMOVE_ROLE_MEMBERS,
  REMOVE_ROLE_POLICIES,
  REMOVE_USER,
  RESET_USER_PASSWORD,
  REVOKE_USER_API_KEY,
  PERMISSION_ATTRIBUTE,
  ROLE,
  SET_ORG_MEMBERSHIP_LOCKED,
  USER,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { withoutPanelSecretDelivery } from "@ontomato/contracts/panel-agent";
import { panelSchemaSecretPaths, splitPanelSecrets } from "@ontomato/contracts/panel-secrets";
import { platformTypeEntries } from "../../product-panels/type-table";
import { describeServerOperation, panelServerOperationLabel, registeredPanelOperation, type PanelOperationHost, type PanelServerOperation } from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";
import { ownerOperationCatalog } from "../../product-panels/owner-operation-catalog";
import { governanceCompositeReadOperations } from "../composite-operation-reads";
import { governanceCompositeWriteOperations } from "../object-permission-reads";


const GOVERNANCE_TYPES = [
  USER,
  PERMISSION_ATTRIBUTE,
  ROLE,
  PERMISSION_POLICY,
  ORG_UNIT,
  ORG_MEMBERSHIP,
  ORG_POSITION,
  ORG_GRANT,
] as const;

const ops = GOVERNANCE_TYPES.flatMap(type => platformObjectTypes[type].operations ?? [])
  .map(id => registeredPanelOperation(id)!.handler);
const formSaveOp = (handlerRef: string) =>
  ops.find(
    (item): item is Extract<PanelServerOperation, { effect: "write"; kind: "form.save" }> =>
      item.effect === "write" && item.kind === "form.save" && item.handlerRef === handlerRef,
  )!;
const targetedActionOp = (handlerRef: string) =>
  ops.find(
    (item): item is Extract<PanelServerOperation, { effect: "write"; kind: "action"; batch: false; targetInput: string }> =>
      item.effect === "write" && item.kind === "action" && item.batch === false && typeof item.targetInput === "string" && item.handlerRef === handlerRef,
  )!;
const untargetedActionOp = (handlerRef: string) =>
  ops.find(
    (item): item is Extract<PanelServerOperation, { effect: "write"; kind: "action"; batch: false; targetInput?: undefined }> =>
      item.effect === "write" && item.kind === "action" && item.batch === false && item.targetInput === undefined && item.handlerRef === handlerRef,
  )!;
const anyWriteOp = (handlerRef: string) =>
  ops.find(
    (item): item is Extract<PanelServerOperation, { effect: "write" }> =>
      item.effect === "write" && item.handlerRef === handlerRef,
  )!;

function hostWith(answer: (path: string, body: Record<string, unknown>) => Response) {
  const sent: { path: string; body: Record<string, unknown> }[] = [];
  const actor = { owner: { domainId: "d1", userId: "u-admin" }, credentials: { token: "tok", locale: "en" } };
  const host: PanelOperationHost = {
    initiator: actor,
    executor: actor,
    async request(path, init) {
      const body = init.body ? JSON.parse(String(init.body)) as Record<string, unknown> : {};
      sent.push({ path, body });
      return answer(path, body);
    },
    async requestWorkbench() {
      throw new Error("Governance owners call the ontology backend, not workbench");
    },
  };
  return { host, sent };
}

describe("governance platform type declarations and registry", () => {
  it("registers every declared operation for all eight governance types with labels in every owner locale", () => {
    const entries = platformTypeEntries();
    for (const typeId of GOVERNANCE_TYPES) {
      const decl = platformObjectTypes[typeId];
      expect(decl).toBeDefined();
      const entry = entries.get(typeId);
      expect(entry).toBeDefined();
      const declaredOps = decl.operations ?? [];
      expect(declaredOps.length).toBeGreaterThan(0);
      expect(entry?.operations?.map(op => op.id)).toEqual(declaredOps);
      for (const opId of declaredOps) {
        const reg = registeredPanelOperation(opId);
        expect(reg, `operation ${opId} should be registered`).toBeDefined();
      }
    }
    const types = new Set<string>(GOVERNANCE_TYPES);
    const declared = ownerOperationCatalog.operations.filter(op => types.has(op.objectType));
    const compositeIds = [
      ...governanceCompositeReadOperations.map(op => op.handlerRef),
      ...governanceCompositeWriteOperations.map(op => op.handlerRef),
    ];
    expect([...declared.map(op => op.id), ...compositeIds].sort()).toEqual(ops.map(op => op.handlerRef).sort());
    for (const op of ops) {
      for (const locale of ["ar", "de", "en", "fr", "it", "ja", "zh-CN", "zh-TW"] as const)
        expect(panelServerOperationLabel(op, locale), `missing ${locale} owner label: ${op.handlerRef}`).toBeTruthy();
    }
  });
});

describe("governance role contribution reads", () => {
  it("declares both contribution reads on platform:Role so a panel may bind them", () => {
    const reads = platformObjectTypes[ROLE].reads ?? {};
    expect(reads.contributionPolicies).toMatchObject({
      source: "object",
      result: "panelRecordList",
      rowType: PERMISSION_POLICY,
    });
    expect(reads.contributionWorkflowSteps).toMatchObject({
      source: "object",
      result: "panelRecordList",
      rowType: "platform:Workflow",
    });
  });
});

describe("governance panel server operations", () => {
  it.each([PERMISSION_POLICY, ORG_UNIT])("reports the identity of a newly created %s", async objectType => {
    const primaryKey = "owner-created";
    const { host } = hostWith(() => Response.json({ kind: "success", data: { id: primaryKey } }));
    const outcome = await formSaveOp(`${objectType}.save`).execute(host, { kind: "draft" }, { values: { name: "New record" } }, "intent-1");
    expect(outcome).toMatchObject({ kind: "success", created: { objectType, primaryKey } });
  });

  it("reads shared common error copy from the owner catalog for policy save and target reads", async () => {
    const locale = "zh-CN";
    const text = ownerOperationCatalog.locales[locale];
    const { host, sent } = hostWith(() => Response.json({ success: false }));
    const localizedHost = { ...host, locale };
    await expect(formSaveOp(`${PERMISSION_POLICY}.save`).execute(localizedHost, { kind: "draft" }, {
      values: { id: "p-1", postName: "Analysts" },
    }, "intent-draft")).rejects.toMatchObject({ code: "TARGET_ID_MISMATCH", message: text["panels.common.draftIdPresent"] });
    await expect(formSaveOp(`${PERMISSION_POLICY}.save`).execute(localizedHost, {
      kind: "object", objectType: PERMISSION_POLICY, primaryKey: "p-1",
    }, {
      values: { id: "p-2", postName: "Analysts" },
    }, "intent-mismatch")).rejects.toMatchObject({ code: "TARGET_ID_MISMATCH", message: text["panels.common.targetIdMismatch"] });
    expect(sent).toHaveLength(0);
    await expect(targetedActionOp(FILL_POLICY_ENTRY_GAPS).targetLabel!(localizedHost, {
      kind: "object", objectType: PERMISSION_POLICY, primaryKey: "p-1",
    })).rejects.toMatchObject({ code: "PERMISSION_POLICY_UNAVAILABLE", message: text["panels.common.targetReadFailed"] });
  });

  it("declares password inputs as secrets and displays a masked reset input", async () => {
    expect(registeredPanelOperation(`${USER}.save`)?.declaration.secretFields).toEqual(["/loginPasswd"]);
    const reset = await describeServerOperation(targetedActionOp(RESET_USER_PASSWORD), undefined);
    expect(reset.secretFields).toEqual(["/newPassword"]);
    expect(panelSchemaSecretPaths(reset.inputSchema)).toEqual(["/newPassword"]);
    expect(splitPanelSecrets({ newPassword: "FixturePassword!" }, reset.secretFields!).redacted).toEqual({});
  });

  it("handles user save, structured field refusal, reset password, add member, and API key lifecycle", async () => {
    const save = formSaveOp(`${USER}.save`);
    const { host, sent } = hostWith((path, body) => {
      if (path === "/api/data-query/panel/governance/users/save" && body.loginCode === "") {
        return Response.json({
          kind: "refusal",
          code: "USER_INVALID",
          message: "Login code is required",
          errors: [{ field: "/loginCode", code: "required", message: "Login code is required" }],
        });
      }
      if (path === "/api/data-query/panel/governance/users/save") {
        return Response.json({ kind: "success", data: { id: "u-2", changedRoleIds: ["r-1"] } });
      }
      if (path === "/api/data-query/panel/governance/users/reset-password") {
        return Response.json({ kind: "success", data: { id: "u-2" } });
      }
      if (path === "/api/data-query/panel/governance/users/add-member") {
        return Response.json({ kind: "success", data: { id: "u-3" } });
      }
      if (path === "/api/data-query/panel/governance/users/revoke-api-key") {
        return Response.json({ kind: "success", data: { id: "u-2" } });
      }
      if (path === "/api/data-query/panel/governance/users/issue-api-key-batch") {
        return Response.json({
          kind: "success",
          data: {
            issuedCount: 1,
            skippedCount: 1,
            issuedUserIds: ["u-1"],
            csv: { filename: "api-keys-d1.csv", contentType: "text/csv;charset=utf-8", content: "loginCode,apiKey\nalice,otm_1\nbob," },
          },
        });
      }
      return Response.json({ kind: "success", data: { id: "u-2" } });
    });

    const invalid = await save.execute(host, { kind: "draft" }, { values: { loginCode: "" } }, "intent-1");
    expect(invalid).toEqual({
      kind: "refusal",
      code: "USER_INVALID",
      message: "Login code is required",
      errors: [{ field: "/loginCode", code: "required", message: "Login code is required" }],
    });

    const created = await save.execute(host, { kind: "draft" }, {
      values: { loginCode: "bob", userName: "Bob", loginPasswd: "FixturePassword!" },
      submittedFields: ["/loginCode", "/userName", "/loginPasswd"],
    }, "intent-2");
    expect(created).toMatchObject({
      kind: "success",
      data: { id: "u-2" },
      created: { objectType: USER, primaryKey: "u-2" },
      // The roles the user joined or left show their members, so they are read again too.
      affected: { objects: [{ objectType: USER, primaryKey: "u-2" }, { objectType: ROLE, primaryKey: "r-1" }], objectTypes: [USER, ROLE] },
    });

    expect(sent).toContainEqual({
      path: "/api/data-query/panel/governance/users/save",
      body: {
        loginCode: "bob", userName: "Bob", loginPasswd: "FixturePassword!",
        submittedFields: ["/loginCode", "/userName", "/loginPasswd"],
      },
    });

    const reset = await targetedActionOp(RESET_USER_PASSWORD).execute(
      host,
      { kind: "object", objectType: USER, primaryKey: "u-2" },
      { newPassword: "NewPassword123!" },
      "intent-3",
    );
    expect(reset).toEqual({
      kind: "success",
      data: { id: "u-2" },
      affected: { objects: [{ objectType: USER, primaryKey: "u-2" }], objectTypes: [USER] },
    });
    expect(sent).toContainEqual({
      path: "/api/data-query/panel/governance/users/reset-password",
      body: { id: "u-2", newPassword: "NewPassword123!" },
    });

    const added = await untargetedActionOp(ADD_USER_MEMBER).execute(host, null, { loginCode: "carol", roleIds: ["r-1"] }, "intent-4");
    expect(added).toMatchObject({
      kind: "success",
      data: { id: "u-3" },
      affected: { objects: [{ objectType: USER, primaryKey: "u-3" }, { objectType: ROLE, primaryKey: "r-1" }], objectTypes: [USER, ROLE] },
    });

    const revoked = await targetedActionOp(REVOKE_USER_API_KEY).execute(
      host,
      { kind: "object", objectType: USER, primaryKey: "u-2" },
      {},
      "intent-6",
    );
    expect(revoked).toMatchObject({ kind: "success", data: { id: "u-2" } });

    const batch = await untargetedActionOp(ISSUE_USER_API_KEY_BATCH).execute(host, null, {
      scope: "selected",
      userIds: ["u-1", "u-2"],
      regenerate: false,
    }, "intent-7");
    expect(batch).toMatchObject({
      kind: "success",
      data: { issuedCount: 1, skippedCount: 1 },
      secret: { download: {
        filename: "api-keys-d1.csv", contentType: "text/csv;charset=utf-8",
        encoding: "utf8", content: expect.stringContaining("alice,otm_1"),
      } },
      affected: {
        objects: [{ objectType: USER, primaryKey: "u-1" }],
        objectTypes: [USER],
      },
    });
    const batchReceipt = withoutPanelSecretDelivery(batch);
    expect(batchReceipt).toMatchObject({ kind: "success", secretGenerated: true, message: expect.any(String) });
    expect(batchReceipt).not.toHaveProperty("secret");
    expect(JSON.stringify(batchReceipt)).not.toContain("otm_1");
  });


  it("reads each member operation's refusals for all its targets in one owner read", async () => {
    const targets = ["u-1", "u-2", "u-admin"].map(primaryKey => ({ kind: "object" as const, objectType: USER, primaryKey }));
    const refusals = { [REMOVE_USER]: [null, null, "Built-in administrator cannot be removed"],
      [REVOKE_USER_API_KEY]: ["No API key", null, null] };
    for (const [operation, reasons] of Object.entries(refusals)) {
      const decided = await refusalsOf(anyWriteOp(operation), targets, () => ready(reasons));
      expect(decided.reads).toEqual([{ call: { type: USER, name: "operationRefusals", parameters: {
        operation, primaryKeys: ["u-1", "u-2", "u-admin"],
      } } }]);
      expect(decided.refusals).toEqual(reasons.map(reason => reason === null ? undefined : { reason }));
    }
  });

  it("handles policy permission mutations and organization membership/grant mutations", async () => {
    const { host, sent } = hostWith((path, body) => {
      if (path === "/api/data-query/panel/governance/users/remove" && body.id === "u-admin") {
        return Response.json({
          kind: "refusal", code: "USER_BUILTIN_ADMIN_PROTECTED", message: "Built-in administrator cannot be removed",
        });
      }
      if (path === "/api/data-query/panel/governance/policies/save") {
        return Response.json({ kind: "success", data: { id: "p-1" } });
      }
      if (path === "/api/data-query/panel/governance/policies/api-permissions/refresh") {
        return Response.json({ kind: "success", data: { refreshed: true } });
      }
      if (path === "/api/data-query/panel/governance/org-units/add-member") {
        return Response.json({
          kind: "success",
          data: { id: "m-1", orgId: "org-1", userId: "u-1", record: { primaryKey: "m-1", label: "Alice", fields: {} } },
        });
      }
      if (path === "/api/data-query/panel/governance/org-memberships/set-locked") {
        return Response.json({
          kind: "success",
          data: { id: "m-1", orgId: "org-1", userId: "u-1", locked: true, record: { primaryKey: "m-1", label: "Alice", fields: {} } },
        });
      }
      if (path === "/api/data-query/panel/governance/org-grants/save") {
        return Response.json({
          kind: "success", data: { id: "org:org-1", deleted: true, removed: ["org:org-1"], recipient: { objectType: ORG_UNIT, primaryKey: "org-1" } },
        });
      }
      return Response.json({ kind: "success", data: { id: "ok" } });
    });

    const policyTarget = { kind: "object" as const, objectType: PERMISSION_POLICY, primaryKey: "p-1" };
    const values = {
      postName: "New name",
      entryIds: ["app-1/entry-1"],
      panelGrants: { "panel-1": "use_edit" },
      agentGrants: { "agent-1": "use_view" },
      createKinds: ["PANEL"],
      actionGrants: [{ actionId: "act-1", scopeKind: "all", className: "", field: "" }],
      dataPermissions: { Order: { fieldPermissions: { amount: 1 } } },
    };
    const submittedFields = [
      "/postName",
      "/entryIds",
      "/panelGrants",
      "/agentGrants",
      "/createKinds",
      "/actionGrants",
      "/dataPermissions/Order/fieldPermissions",
    ];
    const savePolicy = anyWriteOp(`${PERMISSION_POLICY}.save`);
    if (savePolicy.kind !== "form.save") throw new Error("Permission policy must use its owner form");
    expect(await savePolicy.execute(host, policyTarget, {
      values, submittedFields,
    }, "intent-1")).toMatchObject({
      kind: "success",
      data: { id: "p-1" },
      affected: { objectTypes: expect.arrayContaining([PERMISSION_POLICY, ROLE, USER]) },
    });
    expect(sent).toContainEqual({
      path: "/api/data-query/panel/governance/policies/save",
      body: { ...values, id: "p-1", submittedFields },
    });

    const remove = anyWriteOp(REMOVE_USER);
    if (!remove.batch) throw new Error("User removal must support batches");
    const removedUser = { kind: "object", objectType: USER, primaryKey: "u-2" } as const;
    const protectedUser = { kind: "object", objectType: USER, primaryKey: "u-admin" } as const;
    expect(await remove.executeBatch(host, [
      { target: removedUser, input: {} },
      { target: protectedUser, input: {} },
    ], "intent-remove-users")).toMatchObject({
      kind: "batch",
      items: [
        {
          target: { objectType: USER, primaryKey: "u-2" },
          outcome: {
            kind: "success",
            affected: {
              objectTypes: [USER, ROLE, ORG_UNIT, ORG_MEMBERSHIP, ORG_POSITION, ORG_GRANT],
              removed: [{ objectType: USER, primaryKey: "u-2" }],
            },
          },
        },
        {
          target: { objectType: USER, primaryKey: "u-admin" },
          outcome: { kind: "refusal", code: "USER_BUILTIN_ADMIN_PROTECTED" },
        },
      ],
    });

    const deletedRole = await targetedActionOp(DELETE_ROLE).execute(
      host,
      { kind: "object", objectType: ROLE, primaryKey: "r-1" },
      {},
      "intent-delete-role",
    );
    expect(deletedRole).toMatchObject({
      kind: "success",
      affected: {
        objectTypes: [ROLE, USER, ORG_GRANT],
        removed: [{ objectType: ROLE, primaryKey: "r-1" }],
      },
    });

    const deletedPolicy = await targetedActionOp(DELETE_PERMISSION_POLICY).execute(
      host,
      policyTarget,
      {},
      "intent-delete-policy",
    );
    expect(deletedPolicy).toMatchObject({
      kind: "success",
      affected: {
        objectTypes: [PERMISSION_POLICY, ROLE],
        removed: [{ objectType: PERMISSION_POLICY, primaryKey: "p-1" }],
      },
    });

    const deletedOrgUnit = await targetedActionOp(DELETE_ORG_UNIT).execute(
      host,
      { kind: "object", objectType: ORG_UNIT, primaryKey: "org-1" },
      {},
      "intent-delete-org",
    );
    expect(deletedOrgUnit).toMatchObject({
      kind: "success",
      affected: {
        objectTypes: [ORG_UNIT, ORG_MEMBERSHIP, ORG_POSITION, ORG_GRANT],
        removed: [{ objectType: ORG_UNIT, primaryKey: "org-1" }],
      },
    });

    const addOrgMember = await targetedActionOp(ADD_ORG_UNIT_MEMBER).execute(
      host,
      { kind: "object", objectType: ORG_UNIT, primaryKey: "org-1" },
      { userId: "u-1" },
      "intent-5",
    );
    expect(addOrgMember).toMatchObject({
      kind: "success",
      affected: {
        objects: [
          { objectType: ORG_UNIT, primaryKey: "org-1" },
          { objectType: ORG_MEMBERSHIP, primaryKey: "m-1" },
        ],
      },
    });

    const lockMember = await targetedActionOp(SET_ORG_MEMBERSHIP_LOCKED).execute(
      host,
      { kind: "object", objectType: ORG_MEMBERSHIP, primaryKey: "m-1" },
      { locked: true },
      "intent-6",
    );
    expect(lockMember).toMatchObject({ kind: "success", data: { id: "m-1", locked: true } });

    const clearGrant = await formSaveOp(`${ORG_GRANT}.save`).execute(
      host,
      { kind: "object", objectType: ORG_GRANT, primaryKey: "org:org-1" },
      { values: { roleIds: [], scopes: [] } },
      "intent-7",
    );
    expect(clearGrant).toMatchObject({
      kind: "success",
      affected: {
        removed: [{ objectType: ORG_GRANT, primaryKey: "org:org-1" }],
      },
    });

    // Sanity-check destructive operation refs exist
    for (const opRef of [
      REMOVE_USER,
      REVOKE_USER_API_KEY,
      DELETE_ROLE,
      DELETE_PERMISSION_ATTRIBUTE,
      DELETE_PERMISSION_POLICY,
      DELETE_ORG_UNIT,
      REMOVE_ORG_MEMBERSHIP,
      DELETE_ORG_POSITION,
      DELETE_ORG_GRANT,
    ]) {
      expect(anyWriteOp(opRef)).toBeDefined();
    }
  });

  /*
   * A unit's own reads (its member, position and grant counts, its members and positions) and a position's own reads
   * (its roles and scopes) change with what belongs to them, so a write to a membership, position or grant names the
   * unit or position it belongs to, as the owner's answer names it, and the page reads that object again.
   */
  it("names the unit or position a membership, position or grant write belongs to", async () => {
    const { host } = hostWith(path => {
      const answers: Record<string, Record<string, unknown>> = {
        "/api/data-query/panel/governance/org-memberships/remove": { id: "org-1:u-1", orgId: "org-1", userId: "u-1", removed: true },
        "/api/data-query/panel/governance/org-positions/save": { id: "pos-1", orgId: "org-1", record: {} },
        "/api/data-query/panel/governance/org-positions/delete": { id: "pos-1", orgId: "org-1", deleted: true },
        "/api/data-query/panel/governance/org-grants/save": {
          id: "position:pos-1", deleted: false, removed: [], recipient: { objectType: ORG_POSITION, primaryKey: "pos-1" }, record: {},
        },
        "/api/data-query/panel/governance/org-grants/delete": {
          id: "organization:org-1", deleted: true, recipient: { objectType: ORG_UNIT, primaryKey: "org-1" },
        },
      };
      const data = answers[path];
      if (!data) throw new Error(`Unexpected owner call ${path}`);
      return Response.json({ kind: "success", data });
    });
    const unit = { objectType: ORG_UNIT, primaryKey: "org-1" };
    const membership = { objectType: ORG_MEMBERSHIP, primaryKey: "org-1:u-1" };
    const position = { objectType: ORG_POSITION, primaryKey: "pos-1" };

    expect(await targetedActionOp(REMOVE_ORG_MEMBERSHIP).execute(host, { kind: "object", ...membership }, {}, "intent-1"))
      .toMatchObject({ kind: "success", affected: { objects: [membership, unit], removed: [membership] } });
    expect(await formSaveOp(`${ORG_POSITION}.save`).execute(host, { kind: "draft" }, { values: { name: "Lead" } }, "intent-2"))
      .toMatchObject({ kind: "success", created: position, affected: { objects: [position, unit] } });
    expect(await formSaveOp(`${ORG_POSITION}.save`).execute(host, { kind: "object", ...position }, { values: { name: "Head" } }, "intent-3"))
      .toMatchObject({ kind: "success", affected: { objects: [position, unit] } });
    expect(await targetedActionOp(DELETE_ORG_POSITION).execute(host, { kind: "object", ...position }, {}, "intent-4"))
      .toMatchObject({ kind: "success", affected: { objects: [position, unit], removed: [position] } });

    const positionGrant = { objectType: ORG_GRANT, primaryKey: "position:pos-1" };
    expect(await formSaveOp(`${ORG_GRANT}.save`).execute(host, { kind: "object", ...positionGrant }, { values: { roleIds: ["r-1"] } }, "intent-5"))
      .toMatchObject({ kind: "success", affected: { objects: [positionGrant, position], objectTypes: [ORG_GRANT, ORG_UNIT, ORG_POSITION] } });
    const unitGrant = { objectType: ORG_GRANT, primaryKey: "organization:org-1" };
    expect(await targetedActionOp(DELETE_ORG_GRANT).execute(host, { kind: "object", ...unitGrant }, {}, "intent-6"))
      .toMatchObject({ kind: "success", affected: { objects: [unitGrant, unit], objectTypes: [ORG_GRANT, ORG_UNIT], removed: [unitGrant] } });
  });

  /*
   * A role's members and policies are linked both ways: a user's record lists its roles, a policy's counts its roles, and
   * a role's lists both. A write to the link names the objects on both sides, as its request or the owner's answer
   * names them.
   */
  it("names both sides when a role's members or policies, or a user's roles, change", async () => {
    const { host } = hostWith(path => {
      if (path === "/api/data-query/panel/governance/roles/save") {
        return Response.json({ kind: "success", data: { id: "r-new", changedUserIds: ["u-1"], changedPolicyIds: ["p-1", "p-2"] } });
      }
      return Response.json({ kind: "success", data: { id: "r-1" } });
    });
    const role = (primaryKey: string) => ({ objectType: ROLE, primaryKey });
    const user = (primaryKey: string) => ({ objectType: USER, primaryKey });
    const policy = (primaryKey: string) => ({ objectType: PERMISSION_POLICY, primaryKey });

    expect(await formSaveOp(`${ROLE}.save`).execute(host, { kind: "draft" }, { values: { roleName: "Analyst" } }, "intent-1"))
      .toMatchObject({
        kind: "success",
        created: role("r-new"),
        affected: {
          objects: [role("r-new"), user("u-1"), policy("p-1"), policy("p-2")],
          objectTypes: [ROLE, USER, ORG_GRANT, PERMISSION_POLICY],
        },
      });
    for (const [operation, input, linked] of [
      [ADD_ROLE_MEMBERS, { userIds: ["u-1", "u-2"] }, [user("u-1"), user("u-2")]],
      [REMOVE_ROLE_MEMBERS, { userIds: ["u-1"] }, [user("u-1")]],
      [ADD_ROLE_POLICIES, { policyIds: ["p-1"] }, [policy("p-1")]],
      [REMOVE_ROLE_POLICIES, { policyIds: ["p-1", "p-2"] }, [policy("p-1"), policy("p-2")]],
    ] as const) {
      expect(await targetedActionOp(operation).execute(host, { kind: "object", ...role("r-1") }, input, "intent-2"))
        .toMatchObject({ kind: "success", affected: { objects: [role("r-1"), ...linked] } });
    }
  });

  it("includes concrete released position names and keeps-other-orgs notice in removeOrgMembership impact", async () => {
    let inspectPositions: string[] = ["Engineering Lead", "Architecture Reviewer"];
    const { host } = hostWith((path) => {
      if (path.endsWith("/panel/governance/org-memberships/record")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: { primaryKey: "org-1:u-1", className: ORG_MEMBERSHIP, label: "Alice (alice)", fields: {} },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (path.endsWith("/panel/governance/org-memberships/remove/inspect")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: { available: true, positionCount: inspectPositions.length, positions: inspectPositions },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ success: true, data: {} }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const removeOp = targetedActionOp(REMOVE_ORG_MEMBERSHIP);
    expect(removeOp.inspectImpact).toBeDefined();
    const call = { target: { kind: "object" as const, objectType: ORG_MEMBERSHIP, primaryKey: "org-1:u-1" }, input: {} };

    const withPositions = await removeOp.inspectImpact!.inspect(host, [call]);
    expect(withPositions).not.toBeNull();
    expect(withPositions!.objects).toEqual([
      { target: { objectType: ORG_MEMBERSHIP, primaryKey: "org-1:u-1" }, label: "Alice (alice)" },
    ]);
    expect(withPositions!.summary).toContain("Engineering Lead, Architecture Reviewer");
    expect(withPositions!.summary).toContain("other organizations are kept");

    inspectPositions = [];
    const withoutPositions = await removeOp.inspectImpact!.inspect(host, [call]);
    expect(withoutPositions).not.toBeNull();
    expect(withoutPositions!.summary).toContain("no positions held");
    expect(withoutPositions!.summary).toContain("other organizations are kept");
  });

  it.each([
    [REMOVE_ORG_MEMBERSHIP, ORG_MEMBERSHIP],
    [DELETE_ORG_POSITION, ORG_POSITION],
  ] as const)("blocks confirmation for %s when the owner cannot inspect its impact", async (id, objectType) => {
    let message: string | undefined = "属主暂时无法读取影响";
    const { host, sent } = hostWith(path => path.endsWith("/record")
      ? Response.json({ success: true, data: { label: "A" } })
      : Response.json({ success: false, message }));
    host.locale = "zh-CN";
    const inspect = targetedActionOp(id).inspectImpact!;
    const call = { target: { kind: "object" as const, objectType, primaryKey: "a" }, input: {} };
    await expect(inspect.inspect(host, [call])).rejects.toMatchObject({ message });
    message = undefined;
    await expect(inspect.inspect(host, [call])).rejects.toMatchObject({ message: "无法读取影响，暂时不能删除。" });
    expect(sent.every(({ path }) => path.endsWith("/record") || path.endsWith("/inspect"))).toBe(true);
  });

  it("inspects cascade organization deletion impact and rejects owner inspection errors explicitly", async () => {
    let inspectResponse: { success: boolean; data?: unknown; message?: string } = {
      success: true,
      data: {
        available: true,
        unitName: "Sales",
        descendantCount: 2,
        memberCount: 5,
        positionCount: 3,
        grantCount: 2,
        sharedScopeCount: 1,
      },
    };
    const { host } = hostWith((path) => {
      if (path.endsWith("/panel/governance/org-units/record")) {
        return new Response(
          JSON.stringify({ success: true, data: { label: "Sales" } }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (path.endsWith("/panel/governance/org-units/delete/inspect")) {
        return new Response(
          JSON.stringify(inspectResponse),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ success: true, data: {} }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const deleteOp = targetedActionOp(DELETE_ORG_UNIT);
    expect(deleteOp.inspectImpact).toBeDefined();
    const call = { target: { kind: "object" as const, objectType: ORG_UNIT, primaryKey: "org-1" }, input: {} };

    const impact = await deleteOp.inspectImpact!.inspect(host, [call]);
    expect(impact).not.toBeNull();
    expect(impact!.objects).toEqual([{ target: { objectType: ORG_UNIT, primaryKey: "org-1" }, label: "Sales" }]);
    expect(impact!.summary).toContain("2 child organization(s)");
    expect(impact!.summary).toContain("5 member(s)");
    expect(impact!.summary).toContain("3 position(s)");
    expect(impact!.summary).toContain("2 organization grant(s)");
    expect(impact!.summary).toContain("1 external shared-scope reference(s)");

    inspectResponse = { success: false, message: "Inspection failed" };
    await expect(deleteOp.inspectImpact!.inspect(host, [call])).rejects.toMatchObject({
      code: "ORG_UNIT_DELETE_INSPECT_FAILED",
    });

    inspectResponse = { success: true, data: { memberCount: 5 } };
    await expect(deleteOp.inspectImpact!.inspect(host, [call])).rejects.toThrow();
  });

  it("decides user attribute writes by the owner's define access and keeps its field refusals", async () => {
    const target = { kind: "object" as const, objectType: PERMISSION_ATTRIBUTE, primaryKey: "empNo" };
    for (const opId of [`${PERMISSION_ATTRIBUTE}.save`, DELETE_PERMISSION_ATTRIBUTE]) {
      const denied = await refusalsOf(anyWriteOp(opId), [target], () => ready(["Only domain administrators"]));
      expect(denied.reads).toEqual([{ call: { type: PERMISSION_ATTRIBUTE, name: "defineAccess", parameters: {
        operation: opId, primaryKeys: ["empNo"],
      } } }]);
      expect(denied.refusals).toEqual([{ reason: "Only domain administrators" }]);
      const allowed = await refusalsOf(anyWriteOp(opId), [target], () => ready([null]));
      expect(allowed.refusals).toEqual([undefined]);
    }
    const targetless = await refusalsOf(anyWriteOp(`${PERMISSION_ATTRIBUTE}.save`), [null], () => ready(["Only domain administrators"]));
    expect(targetless.reads).toEqual([{ call: { type: PERMISSION_ATTRIBUTE, name: "defineAccess", parameters: {
      operation: `${PERMISSION_ATTRIBUTE}.save`, primaryKeys: null,
    } } }]);
    expect(targetless.refusals).toEqual([{ reason: "Only domain administrators" }]);

    const errors = [{ field: "/matchField", code: "invalid_option", message: "Field age must be a text field" }];
    const { host, sent } = hostWith(path => new Response(JSON.stringify(path.endsWith("/save")
      ? { kind: "refusal", code: "PERMISSION_ATTRIBUTE_INVALID", message: "Field age must be a text field", errors }
      : { kind: "success", data: { id: "empNo", deleted: true } }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const refused = await formSaveOp(`${PERMISSION_ATTRIBUTE}.save`).execute(host, target,
      { values: { matchField: "age" }, submittedFields: ["/matchField"] }, "intent-save");
    expect(refused).toEqual({ kind: "refusal", code: "PERMISSION_ATTRIBUTE_INVALID", message: "Field age must be a text field", errors });
    expect(sent[0]).toEqual({ path: "/api/data-query/panel/governance/permission-attributes/save",
      body: { matchField: "age", id: "empNo", submittedFields: ["/matchField"] } });

    const removed = await targetedActionOp(DELETE_PERMISSION_ATTRIBUTE).execute(host, target, {}, "intent-delete");
    expect(removed).toMatchObject({ kind: "success", affected: {
      objectTypes: [PERMISSION_ATTRIBUTE, PERMISSION_POLICY, USER], removed: [{ objectType: PERMISSION_ATTRIBUTE, primaryKey: "empNo" }],
    } });
    expect(sent[1]!.body).toEqual({ id: "empNo" });
  });

  it("enforces owner unavailable checks on role relation writes", async () => {
    const { host, sent } = hostWith(() => {
      return new Response(
        JSON.stringify({ kind: "success", data: { id: "r-1" } }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    for (const opId of [ADD_ROLE_MEMBERS, REMOVE_ROLE_MEMBERS, ADD_ROLE_POLICIES, REMOVE_ROLE_POLICIES]) {
      const { refusals, reads } = await refusalsOf(targetedActionOp(opId), [{ kind: "object", objectType: ROLE, primaryKey: "r-member" }],
        () => ready(["Managed by domain lifecycle"]));
      expect(reads).toEqual([{ call: { type: ROLE, name: "assignRefusal", parameters: { operation: opId, primaryKeys: ["r-member"] } } }]);
      expect(refusals).toEqual([{ reason: "Managed by domain lifecycle" }]);
    }

    const addPoliciesResult = await targetedActionOp(ADD_ROLE_POLICIES).execute(
      host,
      { kind: "object", objectType: ROLE, primaryKey: "r-1" },
      { policyIds: ["p-1", "p-2"] },
      "intent-add-policies",
    );
    expect(addPoliciesResult).toMatchObject({
      kind: "success",
      data: { id: "r-1" },
      affected: {
        objects: [
          { objectType: ROLE, primaryKey: "r-1" },
          { objectType: PERMISSION_POLICY, primaryKey: "p-1" },
          { objectType: PERMISSION_POLICY, primaryKey: "p-2" },
        ],
        objectTypes: [ROLE, USER, PERMISSION_POLICY],
      },
    });
    expect(sent.some((req) => req.path.endsWith("/panel/governance/roles/add-policies"))).toBe(true);
  });

  it("declares identical effectiveAccess and effectiveAccessCounts reads on platform:User and platform:Role", () => {
    const userReads = platformObjectTypes[USER].reads ?? {};
    const roleReads = platformObjectTypes[ROLE].reads ?? {};
    for (const reads of [userReads, roleReads]) {
      expect(reads.effectiveAccess).toEqual({
        source: "object",
        parameterMode: "fixed",
        params: { category: "keyword" },
        result: "panelRecordList",
      });
      expect(reads.effectiveAccessCounts).toEqual({
        source: "object",
        parameterMode: "fixed",
        params: {},
        result: "panelRecord",
        outputs: {
          entryCount: { kind: "scalar", type: "number" },
          systemInterfaceCount: { kind: "scalar", type: "number" },
          objectCount: { kind: "scalar", type: "number" },
          businessDataCount: { kind: "scalar", type: "number" },
          workflowStepCount: { kind: "scalar", type: "number" },
          totalCount: { kind: "scalar", type: "number" },
          allManagementOperations: { kind: "scalar", type: "boolean" },
          wildcardObjectGrantCount: { kind: "scalar", type: "number" },
        },
      });
    }
    expect(platformObjectTypes[USER].operations ?? []).not.toContain("users.effectiveAccess");
    expect(ops.find((op) => op.handlerRef === "users.effectiveAccess")).toBeUndefined();

  });
});
