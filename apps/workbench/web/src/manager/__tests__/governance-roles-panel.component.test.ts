import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import { ElMessage } from "element-plus/es/components/message/index";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { panelRowOperationKey } from "@ontomato/contracts/panel-projection";
import {
  ADD_ROLE_MEMBERS,
  ADD_ROLE_POLICIES,
  DELETE_ROLE,
  PERMISSION_POLICY,
  platformObjectTypes,
  REMOVE_ROLE_MEMBERS,
  REMOVE_ROLE_POLICIES,
  ROLE,
  USER,
  WORKFLOW,
} from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { PanelNavigationRefused, panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "@ontomato/panel-runtime";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "@ontomato/panel-runtime";
import rolesPanelSource from "../../../../../../packages/builtin-panels/governance/governance-roles/panel.json";
import rolesPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-roles/panel.html?raw";
import rolesPanelModule from "../../../../../../packages/builtin-panels/governance/governance-roles/panel.mjs?raw";
import roleDetailPanelSource from "../../../../../../packages/builtin-panels/governance/governance-role-detail/panel.json";
import roleDetailPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-role-detail/panel.html?raw";
import roleDetailPanelModule from "../../../../../../packages/builtin-panels/governance/governance-role-detail/panel.mjs?raw";

/*
 * 治理层「角色」列表面板（builtin-product-governance-roles）与「角色详情」面板
 * （builtin-product-governance-role-detail）组件级交互回归测试。
 */

const STAMP = "2026-11-26T00:00:00.000Z";

interface MockRoleRow {
  id: string;
  roleName: string;
  roleDesc: string;
  isAdmin: boolean;
  isDomainMember?: boolean;
  memberCount: number;
  policyCount: number;
  deleteUnavailableReason?: string;
}

function makeInitialRoles(): MockRoleRow[] {
  const rows: MockRoleRow[] = [
    {
      id: "10001",
      roleName: "admin",
      roleDesc: "系统内置域管理员角色，拥有全量管理权限",
      isAdmin: true,
      memberCount: 2,
      policyCount: 3,
      deleteUnavailableReason: "内置管理员角色不可删除",
    },
    {
      id: "role-domain-member",
      roleName: "本域成员",
      roleDesc: "系统内置本域成员角色",
      isAdmin: false,
      isDomainMember: true,
      memberCount: 12,
      policyCount: 1,
      deleteUnavailableReason: "内置成员角色由域自动维护，不可删除",
    },
    {
      id: "role-org-grant",
      roleName: "组织授权角色",
      roleDesc: "被组织授权引用的角色，长描述用于验证单行省略和悬停全文展示是否完整保留",
      isAdmin: false,
      memberCount: 0,
      policyCount: 1,
      deleteUnavailableReason: "该角色正被组织授权引用，无法删除",
    },
    {
      id: "role-custom",
      roleName: "审计只读",
      roleDesc: "用于审计查询与报表导出",
      isAdmin: false,
      memberCount: 2,
      policyCount: 2,
    },
  ];
  for (let i = 5; i <= 25; i += 1) {
    rows.push({
      id: `role-extra-${String(i).padStart(2, "0")}`,
      roleName: `业务角色-${String(i).padStart(2, "0")}`,
      roleDesc: `第 ${i} 个业务角色描述`,
      isAdmin: false,
      memberCount: i % 3,
      policyCount: 1,
    });
  }
  return rows;
}

function toRoleRecord(row: MockRoleRow) {
  return {
    primaryKey: row.id,
    className: ROLE,
    label: row.roleName,
    subtitle: row.roleDesc,
    fields: {
      roleId: row.id,
      roleName: row.roleName,
      roleDesc: row.roleDesc,
      roleType: row.isAdmin ? "管理员" : (row.isDomainMember ? "域成员" : "普通"),
      isAdmin: row.isAdmin,
      isDomainMember: Boolean(row.isDomainMember),
      roleSummary: `${row.memberCount} 名成员 · ${row.policyCount} 份策略`,
      ...(row.isDomainMember ? { domainMemberNotice: "域成员角色由域生命周期自动维护，不可在此编辑。" } : {}),
      memberCount: row.memberCount,
      policyCount: row.policyCount,
    },
    tones: {
      roleType: row.isAdmin ? "info" : (row.isDomainMember ? "warning" : "default"),
    },
  };
}

function makeRoleFormDescription(row: MockRoleRow | null) {
  const isAdmin = row?.isAdmin ?? false;
  return {
    fields: [
      {
        path: "/roleName",
        label: "角色名称",
        control: { kind: "text", multiline: false, maxLength: 50 },
        valueSchema: { type: "string" },
        required: true,
        readOnly: isAdmin,
        ...(isAdmin ? { readOnlyReason: "内置管理员角色名称不可修改" } : {}),
      },
      {
        path: "/roleDesc",
        label: "描述",
        control: { kind: "text", multiline: true, maxLength: 200, rows: 3 },
        valueSchema: { type: "string" },
        required: false,
        readOnly: false,
      },
      {
        path: "/userIds",
        label: "分配成员",
        control: {
          kind: "select",
          multiple: true,
          options: [{ value: "u-1", label: "Alice", description: "alice", disabled: false, disabledReason: null }],
        },
        valueSchema: { type: "array", items: { type: "string" } },
        required: false,
        readOnly: false,
      },
      {
        path: "/postIds",
        label: "权限策略",
        control: {
          kind: "select",
          multiple: true,
          options: [{ value: "p-1", label: "审计策略", description: "系统接口权限", disabled: false, disabledReason: null }],
        },
        valueSchema: { type: "array", items: { type: "string" } },
        required: false,
        readOnly: false,
      },
    ],
    values: {
      roleName: row?.roleName ?? "",
      roleDesc: row?.roleDesc ?? "",
      userIds: [],
      postIds: [],
    },
    errors: [],
    save: {
      method: "POST" as const,
      path: "/panel/governance/roles/save",
      bodySchema: { type: "object" },
    },
  };
}

function buildExpandedPanel(panelSource: { manifest: { state: Record<string, unknown>; members: Record<string, Record<string, unknown>> } }) {
  const typeEntries = Object.fromEntries(
    Object.entries(platformObjectTypes).map(([id, def]) => [
      id,
      {
        id,
        label: id,
        reads: def.reads ?? {},
        operations: (def.operations ?? []).map((op) => ({
          id: op,
          label: op,
          kind: op.endsWith(".save") ? ("form.save" as const) : ("action" as const),
          effect: "write" as const,
          batch: false,
          target: op.endsWith(".save")
            ? { source: "draft" as const, objectType: id }
            : { source: "input" as const, input: "role", objectType: id },
          input: [],
        })),
      },
    ]),
  );

  const { state, members, ...decl } = panelSource.manifest;
  const projections = new Map<string, { status: "ready"; projection: Record<string, unknown> }>();
  const placements: Record<string, unknown> = {};

  for (const [member, def] of Object.entries(members)) {
    const typed = def as { id: string; name?: string; description?: string };
    const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
      state: state as never,
      components: sdkComponents as never,
      typeTable: { objectTypes: typeEntries } as never,
    });
    projections.set(typed.id, {
      status: "ready",
      projection: {
        ...projection,
        id: typed.id,
        visibility: "platform",
        domainId: null,
        ownerId: null,
        editable: false,
        revision: 1,
        createdAt: STAMP,
        updatedAt: STAMP,
        name: typed.name ?? member,
        description: typed.description ?? member,
      },
    });
    placements[member] = { ...placement, target: { projectionId: typed.id } };
  }

  return {
    manifest: { ...decl, state, members: placements },
    projections,
  };
}

const cleanups: Array<() => void> = [];

beforeAll(async () => {
  await useTemplateCompiler();
  installWorkbenchI18n();
});

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  for (const fn of cleanups.splice(0)) fn();
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

async function mountRolesListPanel(options?: {
  confirmLeaveUnsaved?: () => Promise<boolean>;
  deleteOutcome?: (targetId: string) => Record<string, unknown>;
  createUnavailableReason?: string;
}) {
  const { manifest, projections } = buildExpandedPanel(rolesPanelSource as never);
  const roles = makeInitialRoles();
  const queryCalls: Array<{ search?: string; page?: { number: number; size: number } }> = [];
  const dispatchedCalls: Array<{ operationId: string; invocation: Record<string, unknown> }> = [];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();
  const confirmLeaveMock = options?.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);

  const { element, template } = codedPanelTarget(rolesPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;

  const panelSdk = panelModuleFor({
    manifest: manifest as never,
    element,
    template,
    install(app) {
      app.use(workbenchI18n());
      provideGlobalConfig(Vue.computed(() => ({ locale: zhCn })), app, true);
    },
    mounted(m) {
      mounted = m;
    },
    run: {
      pageKey: "permissions-roles",
      url: () => "/permissions/roles",
      label: () => "角色",
      initial: { detailPath: "/permissions/roles/detail" },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: notifyMock,
      confirmLeaveUnsaved: confirmLeaveMock,
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-roles" },
    messages: rolesPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (preparation: { intentId: string; operationId: string }) => {
      const last = dispatchedCalls.at(-1);
      const call = (last?.invocation as { call?: { target?: { kind?: string; primaryKey?: string }; input?: { values?: Record<string, unknown> } } })?.call;
      if (preparation.operationId.endsWith(".save")) {
        const values = call?.input?.values ?? {};
        const createdId = `role-new-${roles.length + 1}`;
        roles.unshift({
          id: createdId,
          roleName: String(values.roleName ?? "").trim(),
          roleDesc: String(values.roleDesc ?? ""),
          isAdmin: false,
          memberCount: 0,
          policyCount: 0,
        });
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: {
              kind: "success" as const,
              message: "创建成功",
              data: { id: createdId },
              created: { objectType: ROLE, primaryKey: createdId },
              affected: { objects: [{ objectType: ROLE, primaryKey: createdId }], objectTypes: [ROLE] },
            },
          },
        };
      }
      if (preparation.operationId.endsWith(".deleteRole")) {
        const targetId = call?.target?.primaryKey ?? "";
        if (options?.deleteOutcome) {
          return {
            decision: "confirm" as const,
            response: {
              kind: "dispatched" as const,
              intentId: preparation.intentId,
              outcome: options.deleteOutcome(targetId) as never,
            },
          };
        }
        const index = roles.findIndex((r) => r.id === targetId);
        if (index >= 0) roles.splice(index, 1);
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: { kind: "success" as const, message: "已删除角色", data: { id: targetId } },
          },
        };
      }
      return { decision: "cancel" as const };
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as {
            operationId: string;
            call?: Record<string, unknown>;
            calls?: Record<string, unknown>[];
          };
          dispatchedCalls.push({
            operationId: payload.operationId,
            invocation: payload.call ? { call: payload.call } : { calls: payload.calls },
          });
          const intentId = `00000000-0000-4000-8000-${String(dispatchedCalls.length).padStart(12, "0")}`;
          return new Response(
            JSON.stringify({
              intentId,
              operationId: payload.operationId,
              label: payload.operationId,
              confirmation: { kind: "none" },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      },
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if ("operations" in request && request.operations === true) {
        if (slot === "rolesList") {
          return {
            status: "ready",
            value: {
              deleteRole: {
                handlerRef: DELETE_ROLE,
                label: "删除角色",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "row" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        if (slot === "createRoleForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${ROLE}.save`,
                label: "保存角色",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(options?.createUnavailableReason
                  ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.createUnavailableReason } }
                  : {}),
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "rolesList") {
        const inputs = (request.inputs ?? {}) as { search?: string };
        const runtime = (request.runtimeParams ?? {}) as { search?: string; page?: { number: number; size: number } };
        const search = runtime.search ?? inputs.search ?? "";
        const page = runtime.page;
        queryCalls.push({ ...(search ? { search } : {}), ...(page ? { page } : {}) });
        const keyword = search.trim().toLowerCase();
        const filtered = keyword
          ? roles.filter(
              (r) => r.roleName.toLowerCase().includes(keyword) || r.roleDesc.toLowerCase().includes(keyword),
            )
          : roles;
        const pageNum = page?.number ?? 1;
        const pageSize = page?.size ?? 20;
        const slice = filtered.slice((pageNum - 1) * pageSize, pageNum * pageSize);
        const rowOperations: Record<string, Record<string, { available: boolean; unavailable?: { reason: string } }>> = {};
        for (const row of slice) {
          const rowKey = panelRowOperationKey({ className: ROLE, primaryKey: row.id });
          rowOperations[rowKey] = {
            deleteRole: row.deleteUnavailableReason
              ? { available: false, unavailable: { reason: row.deleteUnavailableReason } }
              : { available: true },
          };
        }
        return {
          status: "ready",
          value: {
            rows: slice.map(toRoleRecord),
            total: filtered.length,
          } as never,
          rowOperations: rowOperations as never,
        };
      }

      if (slot === "createRoleForm") {
        return { status: "ready", value: makeRoleFormDescription(null) as never };
      }

      return { status: "empty" };
    },
  });

  await runPanelModule(rolesPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();

  cleanups.push(() => {
    mounted?.dispose();
  });

  return {
    element,
    mounted: mounted!,
    queryCalls,
    dispatchedCalls,
    navigateMock,
    notifyMock,
    confirmLeaveMock,
  };
}

type RoleDeleteAnswer =
  | { decision: "cancel" }
  | { decision: "confirm"; response: { kind: "dispatched"; intentId: string; outcome: Record<string, unknown> } };

async function mountRoleDetailPanel(options?: {
  role?: MockRoleRow;
  initialTab?: string;
  roleMembersState?: { status: "ready"; value: unknown } | { status: "loading" } | { status: "error"; message: string };
  /** Answers the detail's delete the way the platform host does: what the owner reports changed reaches the page first. */
  deleteAnswer?: (intentId: string) => RoleDeleteAnswer | Promise<RoleDeleteAnswer>;
  saveUnavailableReason?: string;
}) {
  const { manifest, projections } = buildExpandedPanel(roleDetailPanelSource as never);
  const role: MockRoleRow = options?.role ?? {
    id: "role-custom",
    roleName: "普通用户",
    roleDesc: "日常查询角色",
    isAdmin: false,
    isDomainMember: false,
    memberCount: 2,
    policyCount: 2,
  };
  const isReserved = Boolean(role.isDomainMember);
  const assignedPolicies = [
    {
      primaryKey: "p-mgmt",
      className: PERMISSION_POLICY,
      label: "Normal Users",
      fields: {
        policyName: { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-mgmt", label: "Normal Users" },
        policyType: "系统接口权限",
        grantSummary: "管理操作 12 项",
        otherRoles: [{ kind: "reference", className: ROLE, primaryKey: "10001", label: "admin" }],
      },
      tones: { policyType: "info" },
    },
    {
      primaryKey: "p-obj",
      className: PERMISSION_POLICY,
      label: "Application entries",
      fields: {
        policyName: { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-obj", label: "Application entries" },
        policyType: "入口与对象权限",
        grantSummary: "入口 16 · 对象 21",
        otherRoles: [],
      },
      tones: { policyType: "success" },
    },
  ];
  const candidatePolicies = [
    {
      primaryKey: "p-data",
      className: PERMISSION_POLICY,
      label: "业务数据策略",
      fields: {
        policyName: "业务数据策略",
        policyType: "业务数据权限",
        grantSummary: "数据规则 3",
      },
      tones: { policyType: "warning" },
    },
  ];
  const assignedMembers = [
    {
      primaryKey: "u-alice",
      className: USER,
      label: "Alice",
      fields: {
        userName: { kind: "reference", className: USER, primaryKey: "u-alice", label: "Alice" },
        loginCode: "alice",
        otherRoles: [{ kind: "reference", className: ROLE, primaryKey: "10001", label: "admin" }],
      },
    },
    {
      primaryKey: "u-bob",
      className: USER,
      label: "Bob",
      fields: {
        userName: { kind: "reference", className: USER, primaryKey: "u-bob", label: "Bob" },
        loginCode: "bob",
        otherRoles: [],
      },
    },
  ];
  const candidateMembers = [
    {
      primaryKey: "u-carol",
      className: USER,
      label: "Carol",
      fields: {
        userName: "Carol",
        loginCode: "carol",
      },
    },
  ];
  const workflowSteps = [
    {
      primaryKey: "wf-1:1",
      className: WORKFLOW,
      label: "报销审批",
      fields: {
        workflowName: "报销审批",
        step: "1. 部门领导审批",
        scope: "本组织",
      },
    },
  ];
  const effectiveAccessByCategory: Record<string, Array<Record<string, unknown>>> = {
    entry: [
      {
        primaryKey: "entry:app/home",
        label: "Home /home",
        fields: {
          category: "入口",
          object: "Home /home",
          permission: "进入",
          scope: "销售应用",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: role.id, label: role.roleName },
            { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-obj", label: "→ Application entries" },
          ],
        },
      },
    ],
    systemInterface: [
      {
        primaryKey: "systemInterface:authorization.policies.read",
        label: "查看权限策略",
        fields: {
          category: "接口",
          object: "查看权限策略",
          permission: "查看",
          scope: "权限与策略管理",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: role.id, label: role.roleName },
            { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-mgmt", label: "→ Normal Users" },
          ],
        },
      },
    ],
    object: [],
    businessData: [],
    workflowStep: [
      {
        primaryKey: "workflowStep:wf-1:1:" + role.id,
        label: "报销审批",
        fields: {
          category: "流程步骤",
          object: "报销审批",
          permission: "1. 部门领导审批",
          scope: "本组织",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: role.id, label: role.roleName },
          ],
        },
      },
    ],
  };
  const effectiveAccessCalls: Array<string | undefined> = [];

  const dispatchedCalls: Array<{ operationId: string; invocation: Record<string, unknown> }> = [];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const navigateBackMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();

  const { element, template } = codedPanelTarget(roleDetailPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;

  const panelSdk = panelModuleFor({
    manifest: manifest as never,
    element,
    template,
    install(app) {
      app.use(workbenchI18n());
      provideGlobalConfig(Vue.computed(() => ({ locale: zhCn })), app, true);
    },
    mounted(m) {
      mounted = m;
    },
    run: {
      pageKey: "permissions-role-detail",
      url: () => `/permissions/roles/detail?selected=${role.id}`,
      label: () => "角色详情",
      initial: {
        selected: { className: ROLE, primaryKey: role.id },
        catalogPath: "/permissions/roles",
        detailPath: "/permissions/roles/detail",
        policyDetailPath: "/permissions/policies/detail",
        memberDetailPath: "/permissions/members/detail",
        ...(options?.initialTab ? { tab: options.initialTab } : {}),
      },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: notifyMock,
      navigateBack: navigateBackMock,
      confirmLeaveUnsaved: vi.fn().mockResolvedValue(true),
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-role-detail" },
    messages: roleDetailPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (
      preparation: { intentId: string; operationId: string },
      hooks?: { onDispatched?: (response: never) => void },
    ) => {
      if (preparation.operationId === "deleteBtn.delete" && options?.deleteAnswer) {
        const answer = await options.deleteAnswer(preparation.intentId);
        if (answer.decision === "confirm") hooks?.onDispatched?.(answer.response as never);
        const affected = answer.decision === "confirm" ? answer.response.outcome.affected : undefined;
        if (affected) mounted?.refresh(null, affected as never);
        return answer as never;
      }
      return {
        decision: "confirm" as const,
        response: {
          kind: "dispatched" as const,
          intentId: preparation.intentId,
          outcome: { kind: "success" as const, message: "成功", data: { id: role.id } },
        },
      };
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as {
            operationId: string;
            call?: Record<string, unknown>;
            calls?: Record<string, unknown>[];
            agentRun?: unknown;
          };
          dispatchedCalls.push({
            operationId: payload.operationId,
            invocation: payload.call ? { call: payload.call } : { calls: payload.calls },
          });
          const intentId = `00000000-0000-4000-8000-${String(dispatchedCalls.length).padStart(12, "0")}`;
          return new Response(
            JSON.stringify({
              intentId,
              operationId: payload.operationId,
              label: payload.operationId,
              confirmation: { kind: "none" },
              // An agent's page action waits for the person to confirm it in the conversation.
              ...(payload.agentRun
                ? { autoMode: false, questionId: `00000000-0000-4000-9000-${String(dispatchedCalls.length).padStart(12, "0")}` }
                : {}),
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      },
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if ("operations" in request && request.operations === true) {
        if (slot === "roleAssignments") {
          const unavailable = isReserved
            ? { reason: "域成员角色由域生命周期自动维护，不可在此编辑。" }
            : options?.saveUnavailableReason
              ? { code: "MANAGEMENT_FORBIDDEN", reason: options.saveUnavailableReason }
              : undefined;
          return {
            status: "ready",
            value: {
              addMembers: { handlerRef: ADD_ROLE_MEMBERS, label: "添加角色成员", kind: "action", effect: "write", batch: false, target: { source: "input", input: "role" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" }, ...(unavailable ? { unavailable } : {}) },
              removeMembers: { handlerRef: REMOVE_ROLE_MEMBERS, label: "移出角色成员", kind: "action", effect: "write", batch: false, target: { source: "input", input: "role" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" }, ...(unavailable ? { unavailable } : {}) },
              addPolicies: { handlerRef: ADD_ROLE_POLICIES, label: "添加角色策略", kind: "action", effect: "write", batch: false, target: { source: "input", input: "role" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" }, ...(unavailable ? { unavailable } : {}) },
              removePolicies: { handlerRef: REMOVE_ROLE_POLICIES, label: "移出角色策略", kind: "action", effect: "write", batch: false, target: { source: "input", input: "role" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" }, ...(unavailable ? { unavailable } : {}) },
            } as never,
          };
        }
        if (slot === "deleteBtn") {
          return {
            status: "ready",
            value: {
              delete: {
                handlerRef: DELETE_ROLE,
                label: "删除角色",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "role" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(role.deleteUnavailableReason ? { unavailable: { reason: role.deleteUnavailableReason } } : {}),
              },
            } as never,
          };
        }
        if (slot === "editMetaForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${ROLE}.save`,
                label: "保存角色",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(options?.saveUnavailableReason
                  ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.saveUnavailableReason } }
                  : {}),
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "headerTitle" || slot === "domainMemberBanner") {
        return { status: "ready", value: toRoleRecord(role) as never };
      }
      if (slot === "editMetaForm") {
        return { status: "ready", value: makeRoleFormDescription(role) as never };
      }
      if (slot === "rolePoliciesList") {
        return { status: "ready", value: assignedPolicies as never };
      }
      if (slot === "roleMembersList") {
        return (options?.roleMembersState ?? { status: "ready", value: assignedMembers }) as never;
      }
      if (slot === "roleWorkflowStepsList") {
        return { status: "ready", value: workflowSteps as never };
      }
      if (slot === "effectiveAccessCounts") {
        return {
          status: "ready",
          value: {
            primaryKey: role.id,
            className: ROLE,
            label: role.roleName,
            fields: { totalCount: 3 },
            outputs: {
              entryCount: 1,
              systemInterfaceCount: 1,
              productObjectCount: 0,
              capabilityObjectCount: 0,
              businessDataCount: 0,
              workflowStepCount: 1,
              totalCount: 3,
            },
          } as never,
        };
      }
      if (slot === "roleEffectiveAccessList") {
        const inputs = (request.inputs ?? {}) as { accessCategory?: string; category?: string };
        const runtime = (request.runtimeParams ?? {}) as { category?: string };
        const category = runtime.category ?? inputs.category ?? inputs.accessCategory ?? "entry";
        effectiveAccessCalls.push(category);
        return {
          status: "ready",
          value: (effectiveAccessByCategory[category] ?? []) as never,
        };
      }
      if (slot === "policyPicker") {
        return { status: "ready", value: candidatePolicies as never };
      }
      if (slot === "memberPicker") {
        return { status: "ready", value: candidateMembers as never };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(roleDetailPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();

  cleanups.push(() => {
    mounted?.dispose();
  });

  return {
    element,
    mounted: mounted!,
    dispatchedCalls,
    effectiveAccessCalls,
    navigateMock,
    navigateBackMock,
    notifyMock,
  };
}

describe("governance-roles list built-in panel component", () => {
  it("renders list with 20 rows, navigates to detail on row click, searches, copies ID, and collapses delete into ···", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    const { element, queryCalls, navigateMock } = await mountRolesListPanel();

    await vi.waitFor(() => {
      expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
    }, { timeout: 15_000 });

    expect(element.textContent).toContain("角色");
    expect(element.textContent).toContain("创建角色");
    expect(queryCalls[0]?.page).toEqual({ number: 1, size: 20 });

    // No inline edit button; delete is collapsed into ··· overflow
    expect(element.querySelector('[data-local-action="edit"]')).toBeNull();
    expect(element.querySelector(".sdk-object-list-action-more-btn")).not.toBeNull();

    // Clicking a row opens role detail
    const firstRow = element.querySelector<HTMLTableRowElement>("tbody tr")!;
    firstRow.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/roles/detail?selected=10001");

    // Copy ID button does not trigger row navigation
    navigateMock.mockClear();
    const copyBtn = firstRow.querySelector<HTMLButtonElement>(".roles-copy-btn")!;
    copyBtn.click();
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith("10001");
    expect(navigateMock).not.toHaveBeenCalled();

    // Description uses ObjectList's shared single-line truncation and full-text hover title.
    const thirdRow = element.querySelectorAll("tbody tr")[2]!;
    const descCell = thirdRow.querySelector<HTMLTableCellElement>("td:nth-child(3)");
    expect(thirdRow.querySelector(".roles-desc-text")).toBeNull();
    expect(descCell?.classList.contains("sdk-object-list-col-shrink")).toBe(true);
    expect(descCell?.getAttribute("data-tooltip")).toBe(
      "被组织授权引用的角色，长描述用于验证单行省略和悬停全文展示是否完整保留",
    );

    // Search via toolbar input + query button
    const searchInput = element.querySelector<HTMLInputElement>('.roles-search-input input')!;
    searchInput.value = "审计只读";
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    element.querySelector<HTMLButtonElement>('[data-test="roles-query-btn"]')!.click();
    await vi.waitFor(() => {
      expect(element.querySelectorAll("tbody tr")).toHaveLength(1);
    });
    expect(element.querySelector("tbody tr")!.textContent).toContain("审计只读");
  }, 20_000);

  it("opens create-only modal with name & description only, guards unsaved close, and jumps to new role detail", async () => {
    const confirmLeaveUnsaved = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { element, mounted, dispatchedCalls, navigateMock } = await mountRolesListPanel({
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
    }, { timeout: 15_000 });

    element.querySelector<HTMLButtonElement>('[data-test="create-role-btn"]')!.click();
    await vi.waitFor(() => {
      expect(document.querySelector(".el-dialog input")).not.toBeNull();
    });

    // Only /roleName and /roleDesc are rendered (no member/policy multi-selects)
    const dialogText = document.querySelector(".el-dialog")!.textContent ?? "";
    expect(dialogText).toContain("角色名称");
    expect(dialogText).toContain("描述");
    expect(dialogText).not.toContain("分配成员");
    expect(dialogText).not.toContain("权限策略");

    const nameInput = document.querySelector<HTMLInputElement>(".el-dialog input")!;
    nameInput.value = "数据专员";
    nameInput.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();

    // Unsaved close guard rejects first attempt
    const closeBtn = document.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!;
    closeBtn.click();
    await flushPromises();
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(1);
    expect(mounted.instance.state.values.value.creating).toBe(true);

    // Confirm create -> dispatches platform:Role.save and navigates to the created role's detail page
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-test="role-dialog-confirm-btn"]')!;
    await vi.waitFor(() => expect(confirmBtn.disabled).toBe(false));
    confirmBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId.endsWith(".save"))).toBe(true);
      expect(navigateMock).toHaveBeenCalledWith("/permissions/roles/detail?selected=role-new-26");
    });
  }, 20_000);

  it("exposes owner-guarded delete inside ··· overflow with hover reason and dispatches roles.delete without leaving the catalog", async () => {
    const { element, dispatchedCalls, navigateMock } = await mountRolesListPanel({
      deleteOutcome: (targetId) => ({
        kind: "success",
        message: "已删除角色",
        data: { deleted: true },
        affected: {
          objects: [{ objectType: ROLE, primaryKey: targetId }],
          objectTypes: [ROLE],
          removed: [{ objectType: ROLE, primaryKey: targetId }],
        },
      }),
    });

    await vi.waitFor(() => {
      expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
    }, { timeout: 15_000 });

    const rows = [...element.querySelectorAll("tbody tr")];

    // Reserved domain-member role (row 1) delete item carries owner reason in UnavailableTooltip and is disabled
    rows[1]!.querySelector<HTMLButtonElement>(".sdk-object-list-action-more-btn")!.click();
    await flushPromises();
    const reservedDeleteItem = [...document.querySelectorAll<HTMLElement>('[data-operation="deleteRole"]')].find(
      (el) => el.querySelector<HTMLElement>(".sdk-unavailable-trigger")?.getAttribute("aria-label")
        === "删除: 内置成员角色由域自动维护，不可删除",
    );
    expect(reservedDeleteItem).toBeDefined();
    expect(reservedDeleteItem?.getAttribute("title")).toBeNull();
    expect(reservedDeleteItem?.querySelector<HTMLElement>(".sdk-unavailable-trigger")?.getAttribute("tabindex")).toBe("0");
    expect(reservedDeleteItem?.classList.contains("is-disabled") || reservedDeleteItem?.getAttribute("aria-disabled") === "true").toBe(true);

    // Custom role (row 3) delete item is enabled and dispatches roles.delete
    rows[3]!.querySelector<HTMLButtonElement>(".sdk-object-list-action-more-btn")!.click();
    await flushPromises();
    const enabledDeleteItems = [...document.querySelectorAll<HTMLElement>('[data-operation="deleteRole"]')].filter(
      (el) => !el.classList.contains("is-disabled") && el.getAttribute("aria-disabled") !== "true",
    );
    expect(enabledDeleteItems.length).toBeGreaterThan(0);
    enabledDeleteItems[0]!.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "rolesList.deleteRole")).toBe(true);
    });
    expect(dispatchedCalls.find((c) => c.operationId === "rolesList.deleteRole")).toMatchObject({
      invocation: {
        call: {
          target: { kind: "object", objectType: ROLE, primaryKey: "role-custom" },
          input: {},
        },
      },
    });
    await flushPromises();
    expect(navigateMock).not.toHaveBeenCalled();
  }, 20_000);
});

describe("governance-role-detail built-in panel component", () => {
  it("renders header summary, three tabs with counts, policy/member navigation, pickers with impact text, and remove actions", async () => {
    const { element, mounted, dispatchedCalls, navigateMock } = await mountRoleDetailPanel();

    await vi.waitFor(() => {
      expect(element.textContent).toContain("普通用户");
      expect(element.textContent).toContain("2 名成员 · 2 份策略");
      expect(element.querySelector('[data-test="tab-summary"]')?.textContent).toContain("(3)");
    }, { timeout: 5000 });

    // Single-row underline tabs show counts
    expect(element.querySelector('[data-test="tab-policies"]')?.textContent).toContain("权限策略");
    expect(element.querySelector('[data-test="tab-policies"]')?.textContent).toContain("(2)");
    expect(element.querySelector('[data-test="tab-members"]')?.textContent).toContain("成员");
    expect(element.querySelector('[data-test="tab-members"]')?.textContent).toContain("(2)");
    expect(element.querySelector('[data-test="tab-workflow-steps"]')?.textContent).toContain("流程步骤");
    expect(element.querySelector('[data-test="tab-workflow-steps"]')?.textContent).toContain("(1)");
    expect(element.querySelector('[data-test="tab-summary"]')?.textContent).toContain("权限汇总");
    expect(element.querySelector('[data-test="tab-summary"]')?.textContent).toContain("(3)");

    // Policies table renders policy link, type tag, grantSummary, otherRoles chip & "仅本角色" fallback
    expect(element.textContent).toContain("Normal Users");
    expect(element.textContent).toContain("管理操作 12 项");
    expect(element.textContent).toContain("入口 16 · 对象 21");
    expect(element.textContent).toContain("仅本角色");

    // Clicking policy name navigates to policy detail; clicking sibling role navigates to role detail
    const policyLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "Normal Users",
    )!;
    policyLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=p-mgmt");

    const otherRoleLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "admin",
    )!;
    otherRoleLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/roles/detail?selected=10001");

    // Removing a policy dispatches roles.removePolicies
    const removePolicyBtn = element.querySelector<HTMLButtonElement>('[data-test="remove-policy-btn"]')!;
    removePolicyBtn.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "roleAssignments.removePolicies")).toBe(true);
    });
    expect(dispatchedCalls.find((c) => c.operationId === "roleAssignments.removePolicies")).toMatchObject({
      invocation: { call: { input: { policyIds: ["p-mgmt"] } } },
    });

    // "+ Add policies" PickerDialog shows impact text in #extra and dispatches roles.addPolicies
    element.querySelector<HTMLButtonElement>('[data-test="add-policies-btn"]')!.click();
    await vi.waitFor(() => {
      expect(document.querySelector('[data-picker-extra] [data-test="add-policies-impact"]')?.textContent).toContain("将影响本角色 2 名成员");
      expect(document.querySelector('[data-picker-option="p-data"]')).not.toBeNull();
    });
    const policyOption = document.querySelector<HTMLElement>('[data-picker-option="p-data"]')!;
    policyOption.click();
    await flushPromises();
    const confirmAddPolicies = document.querySelector<HTMLButtonElement>("[data-picker-confirm]")!;
    await vi.waitFor(() => expect(confirmAddPolicies.disabled).toBe(false));
    confirmAddPolicies.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "roleAssignments.addPolicies")).toBe(true);
    });
    expect(dispatchedCalls.find((c) => c.operationId === "roleAssignments.addPolicies")).toMatchObject({
      invocation: { call: { input: { policyIds: ["p-data"] } } },
    });

    // Switch to Members tab -> updates deep-linked tab state, navigates to member detail, removes & adds members
    element.querySelector<HTMLButtonElement>('[data-test="tab-members"]')!.click();
    await flushPromises();
    expect(mounted.instance.state.values.value.tab).toBe("members");

    const memberLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "Alice",
    )!;
    memberLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/members/detail?selected=u-alice");

    const removeMemberBtn = element.querySelector<HTMLButtonElement>('[data-test="remove-member-btn"]')!;
    removeMemberBtn.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "roleAssignments.removeMembers")).toBe(true);
    });
    expect(dispatchedCalls.find((c) => c.operationId === "roleAssignments.removeMembers")).toMatchObject({
      invocation: { call: { input: { userIds: ["u-alice"] } } },
    });

    element.querySelector<HTMLButtonElement>('[data-test="add-members-btn"]')!.click();
    await vi.waitFor(() => {
      expect(document.querySelector('[data-picker-option="u-carol"]')).not.toBeNull();
    });
    const memberOption = document.querySelector<HTMLElement>('[data-picker-option="u-carol"]')!;
    memberOption.click();
    await flushPromises();
    const confirmAddMembers = document.querySelector<HTMLButtonElement>("[data-picker-confirm]")!;
    await vi.waitFor(() => expect(confirmAddMembers.disabled).toBe(false));
    confirmAddMembers.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "roleAssignments.addMembers")).toBe(true);
    });
    expect(dispatchedCalls.find((c) => c.operationId === "roleAssignments.addMembers")).toMatchObject({
      invocation: { call: { input: { userIds: ["u-carol"] } } },
    });

    // Switch to Workflow steps tab -> renders read-only contributionWorkflowSteps
    element.querySelector<HTMLButtonElement>('[data-test="tab-workflow-steps"]')!.click();
    await flushPromises();
    expect(mounted.instance.state.values.value.tab).toBe("workflowSteps");
    expect(element.textContent).toContain("报销审批");
    expect(element.textContent).toContain("1. 部门领导审批");

    // Switch to Permission summary tab -> shows ObjectList filtered by category (default "entry") & clickable sources
    element.querySelector<HTMLButtonElement>('[data-test="tab-summary"]')!.click();
    await flushPromises();
    expect(mounted.instance.state.values.value.tab).toBe("summary");
    expect(mounted.instance.state.values.value.accessCategory).toBe("entry");
    await vi.waitFor(() => {
      expect(element.textContent).toContain("共 3 项");
      expect(element.textContent).toContain("Home /home");
      expect(element.textContent).toContain("销售应用");
      expect(element.textContent).toContain("→ Application entries");
    });

    // Category dropdown displays counts for the selected default category ("入口 (1)")
    const categorySelect = element.querySelector('[data-test="access-category-select"]');
    expect(categorySelect?.textContent).toContain("入口 (1)");

    const summaryPolicyLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "→ Application entries",
    )!;
    summaryPolicyLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=p-obj");

    // Switching category state re-reads effectiveAccess for the chosen category
    mounted.instance.state.set("accessCategory", "systemInterface");
    await vi.waitFor(() => {
      expect(element.textContent).toContain("查看权限策略");
      expect(element.textContent).toContain("权限与策略管理");
      expect(element.textContent).toContain("查看");
      expect(element.textContent).toContain("→ Normal Users");
    });

    // Edit name & description modal renders only /roleName and /roleDesc
    element.querySelector<HTMLButtonElement>('[data-test="edit-meta-btn"]')!.click();
    await vi.waitFor(() => {
      expect(document.querySelector(".role-meta-dialog-body input")).not.toBeNull();
    });
    const metaText = document.querySelector(".role-meta-dialog-body")!.textContent ?? "";
    expect(metaText).toContain("角色名称");
    expect(metaText).toContain("描述");
    expect(metaText).not.toContain("分配成员");
    expect(metaText).not.toContain("权限策略");
  }, 20_000);

  it("renders reserved domain-member role as read-only with lifecycle notice and no edit/add/remove actions", async () => {
    const { element } = await mountRoleDetailPanel({
      role: {
        id: "role-domain-member",
        roleName: "本域成员",
        roleDesc: "系统内置本域成员角色",
        isAdmin: false,
        isDomainMember: true,
        memberCount: 12,
        policyCount: 1,
        deleteUnavailableReason: "内置成员角色由域自动维护，不可删除",
      },
    });

    await vi.waitFor(() => {
      expect(element.textContent).toContain("本域成员");
      expect(element.textContent).toContain("域成员角色由域生命周期自动维护，不可在此编辑。");
    }, { timeout: 5000 });

    expect(element.querySelector('[data-test="edit-meta-btn"]')).toBeNull();
    expect(element.querySelector('[data-test="add-policies-btn"]')).toBeNull();
    expect(element.querySelector('[data-test="add-members-btn"]')).toBeNull();
    expect(element.querySelector('[data-test="remove-policy-btn"]')).toBeNull();
    expect(element.querySelector('[data-test="remove-member-btn"]')).toBeNull();

    // Reserved domain-member role can still inspect its Permission summary tab
    element.querySelector<HTMLButtonElement>('[data-test="tab-summary"]')!.click();
    await flushPromises();
    await vi.waitFor(() => {
      expect(element.textContent).toContain("Home /home");
      expect(element.textContent).toContain("→ Application entries");
    });
  }, 20_000);

  it("hides member tab count and policy-impact line when member total is unknown", async () => {
    const { element } = await mountRoleDetailPanel({
      roleMembersState: { status: "loading" },
    });

    await vi.waitFor(() => {
      expect(element.textContent).toContain("普通用户");
      expect(element.querySelector('[data-test="tab-policies"]')?.textContent).toContain("(2)");
    }, { timeout: 15_000 });
    expect(element.querySelector('[data-test="tab-members"]')?.querySelector(".role-tab-count")).toBeNull();
    element.querySelector<HTMLButtonElement>('[data-test="add-policies-btn"]')!.click();
    await vi.waitFor(() => {
      expect(element.querySelector('[data-picker-option="p-data"]')).not.toBeNull();
    });
    expect(element.querySelector("[data-picker-extra]")).toBeNull();
    expect(element.querySelector('[data-test="add-policies-impact"]')).toBeNull();
  }, 20_000);

  const AGENT_RUN = {
    sessionId: "11111111-1111-4111-8111-111111111111",
    runId: "22222222-2222-4222-8222-222222222222",
    toolCallId: "call-role-delete",
  };

  function deleted(intentId: string, removedId: string): RoleDeleteAnswer {
    return {
      decision: "confirm",
      response: {
        kind: "dispatched",
        intentId,
        outcome: {
          kind: "success",
          message: "已删除角色",
          data: { deleted: true },
          affected: {
            objects: [{ objectType: ROLE, primaryKey: removedId }],
            objectTypes: [ROLE],
            removed: [{ objectType: ROLE, primaryKey: removedId }],
          },
        },
      },
    };
  }

  async function clickDetailDelete(element: HTMLElement) {
    await vi.waitFor(() => {
      expect(element.querySelector('[data-test="more-actions-btn"]')).not.toBeNull();
    }, { timeout: 15_000 });
    element.querySelector<HTMLButtonElement>('[data-test="more-actions-btn"]')!.click();
    let deleteButton: HTMLButtonElement | undefined;
    await vi.waitFor(() => {
      deleteButton = [...document.querySelectorAll<HTMLButtonElement>(".role-detail-more-menu button")]
        .find((button) => button.textContent?.includes("删除角色") && !button.disabled);
      expect(deleteButton).toBeDefined();
    });
    deleteButton!.click();
  }

  it("leaves the deleted role for the role catalog once its own delete succeeds, after the removed selection is let go", async () => {
    const { element, mounted, dispatchedCalls, navigateMock } = await mountRoleDetailPanel({
      deleteAnswer: (intentId) => deleted(intentId, "role-custom"),
    });

    await clickDetailDelete(element);

    await vi.waitFor(() => {
      expect(navigateMock).toHaveBeenCalledWith("/permissions/roles");
    });
    expect(dispatchedCalls.filter((call) => call.operationId === "deleteBtn.delete")).toHaveLength(1);
    expect(mounted.instance.state.values.value.selected).toBeNull();
    expect(navigateMock).toHaveBeenCalledTimes(1);
  }, 20_000);

  it("stays on a role opened while another role's delete ran, even when the receipt removed both", async () => {
    let release: ((answer: RoleDeleteAnswer) => void) | undefined;
    const { element, mounted, navigateMock } = await mountRoleDetailPanel({
      deleteAnswer: () => new Promise<RoleDeleteAnswer>((resolve) => { release = resolve; }),
    });
    await clickDetailDelete(element);
    await vi.waitFor(() => expect(release).toBeDefined());
    mounted.instance.state.set("selected", { className: ROLE, primaryKey: "role-next" });
    await Vue.nextTick();
    const both = [{ objectType: ROLE, primaryKey: "role-custom" }, { objectType: ROLE, primaryKey: "role-next" }];
    release!({
      decision: "confirm",
      response: {
        kind: "dispatched",
        intentId: "00000000-0000-4000-8000-000000000001",
        outcome: { kind: "success", data: {}, affected: { objects: both, objectTypes: [ROLE], removed: both } },
      },
    });
    await flushPromises();
    await Vue.nextTick();
    expect(navigateMock).not.toHaveBeenCalled();
  }, 20_000);

  it("keeps the successful delete and says why when leaving for the catalog fails", async () => {
    // Messages from earlier tests would absorb these identical ones as repeats instead of showing them here.
    ElMessage.closeAll();
    const { element, mounted, dispatchedCalls, navigateMock } = await mountRoleDetailPanel({
      deleteAnswer: (intentId) => deleted(intentId, "role-custom"),
    });
    navigateMock.mockRejectedValueOnce(new Error("角色目录暂不可用"));

    await clickDetailDelete(element);

    await vi.waitFor(() => {
      expect(navigateMock).toHaveBeenCalledWith("/permissions/roles");
      expect(document.body.textContent).toContain("角色目录暂不可用");
      expect(document.body.textContent).toContain("已删除角色");
    });
    // The failure is said once, in the page's error message.
    expect([...document.querySelectorAll(".el-message--error")].filter((message) => message.textContent?.includes("角色目录暂不可用")))
      .toHaveLength(1);
    expect(dispatchedCalls.filter((call) => call.operationId === "deleteBtn.delete")).toHaveLength(1);
    expect(mounted.instance.state.values.value.selected).toBeNull();
  }, 20_000);

  it("does not say again a catalog address the host refused and already said why", async () => {
    ElMessage.closeAll();
    const { element, navigateMock } = await mountRoleDetailPanel({
      deleteAnswer: (intentId) => deleted(intentId, "role-custom"),
    });
    // As the platform host does for an address it has no page for: it says why, then refuses with the same reason.
    navigateMock.mockImplementationOnce(async (address: string) => {
      const reason = new PanelNavigationRefused(`无法打开 ${address}`);
      ElMessage.error(reason.message);
      throw reason;
    });

    await clickDetailDelete(element);

    await vi.waitFor(() => {
      expect(navigateMock).toHaveBeenCalledWith("/permissions/roles");
      expect(document.body.textContent).toContain("已删除角色");
    });
    await flushPromises();
    const refusals = [...document.querySelectorAll(".el-message--error")]
      .filter((message) => message.textContent?.includes("无法打开 /permissions/roles"));
    expect(refusals).toHaveLength(1);
    expect(refusals[0]!.querySelector(".el-badge")).toBeNull();
  }, 20_000);

  it("leaves the deleted role when the batch item that removed it succeeded", async () => {
    const removedRole = { objectType: ROLE, primaryKey: "role-custom" };
    const { element, navigateMock } = await mountRoleDetailPanel({
      deleteAnswer: (intentId) => ({
        decision: "confirm",
        response: {
          kind: "dispatched",
          intentId,
          outcome: {
            kind: "batch",
            items: [{
              target: removedRole,
              outcome: { kind: "success", data: {}, affected: { objects: [removedRole], objectTypes: [ROLE], removed: [removedRole] } },
            }],
            affected: { objects: [removedRole], objectTypes: [ROLE], removed: [removedRole] },
          },
        },
      }),
    });
    await clickDetailDelete(element);
    await vi.waitFor(() => expect(navigateMock).toHaveBeenCalledWith("/permissions/roles"));
  }, 20_000);

  it("leaves the deleted role after an agent's delete is confirmed in the conversation", async () => {
    const { element, mounted, navigateMock } = await mountRoleDetailPanel({
      deleteAnswer: (intentId) => deleted(intentId, "role-custom"),
    });
    await vi.waitFor(() => {
      expect(element.querySelector('[data-test="more-actions-btn"]')).not.toBeNull();
    }, { timeout: 15_000 });
    element.querySelector<HTMLButtonElement>('[data-test="more-actions-btn"]')!.click();
    await flushPromises();

    const awaiting = await mounted.instance.executeAction({ operation: "deleteBtn.delete", agentRun: AGENT_RUN });
    if (!awaiting.ok || awaiting.kind !== "awaiting_confirmation") throw new Error(`Expected confirmation: ${JSON.stringify(awaiting)}`);
    expect(navigateMock).not.toHaveBeenCalled();

    await expect(awaiting.confirmation.dispatch()).resolves.toMatchObject({ ok: true });
    await vi.waitFor(() => {
      expect(navigateMock).toHaveBeenCalledWith("/permissions/roles");
    });
  }, 20_000);

  it("stays on the role when its delete is cancelled, refused, fails or removes another role", async () => {
    const removedRole = { objectType: ROLE, primaryKey: "role-custom" };
    const answers: Array<(intentId: string) => RoleDeleteAnswer> = [
      // A failure may still report what it changed (a partial save): only a success leaves.
      (intentId) => ({
        decision: "confirm",
        response: {
          kind: "dispatched",
          intentId,
          outcome: {
            kind: "failure",
            code: "ROLE_DELETE_FAILED",
            message: "删除失败",
            affected: { objects: [removedRole], objectTypes: [ROLE], removed: [removedRole] },
          },
        },
      }),
      // Only the item that removed this role vouches for it, not another item's success or the batch's summary.
      (intentId) => ({
        decision: "confirm",
        response: {
          kind: "dispatched",
          intentId,
          outcome: {
            kind: "batch",
            items: [
              { target: { objectType: ROLE, primaryKey: "role-other" }, outcome: { kind: "success", data: {} } },
              { target: removedRole, outcome: { kind: "failure", code: "ROLE_DELETE_FAILED", message: "删除失败" } },
            ],
            affected: { objects: [removedRole], objectTypes: [ROLE], removed: [removedRole] },
          },
        },
      }),
      () => ({ decision: "cancel" }),
      (intentId) => ({
        decision: "confirm",
        response: { kind: "dispatched", intentId, outcome: { kind: "refusal", code: "ROLE_IN_USE", message: "角色正被引用" } },
      }),
      (intentId) => ({
        decision: "confirm",
        response: { kind: "dispatched", intentId, outcome: { kind: "failure", code: "ROLE_DELETE_FAILED", message: "删除失败" } },
      }),
      (intentId) => deleted(intentId, "role-other"),
    ];
    for (const answer of answers) {
      const { element, mounted, dispatchedCalls, navigateMock } = await mountRoleDetailPanel({ deleteAnswer: answer });
      try {
        await clickDetailDelete(element);
        await vi.waitFor(() => {
          expect(dispatchedCalls.filter((call) => call.operationId === "deleteBtn.delete")).toHaveLength(1);
        });
        await flushPromises();
        await Vue.nextTick();
        expect(navigateMock).not.toHaveBeenCalled();
      } finally {
        mounted.dispose();
        document.body.innerHTML = "";
      }
    }
  }, 40_000);

  it("ignores a delete receipt that arrives after the page moved to another role or closed", async () => {
    let release: ((answer: RoleDeleteAnswer) => void) | undefined;
    const moved = await mountRoleDetailPanel({
      deleteAnswer: () => new Promise<RoleDeleteAnswer>((resolve) => { release = resolve; }),
    });
    await clickDetailDelete(moved.element);
    await vi.waitFor(() => expect(release).toBeDefined());
    moved.mounted.instance.state.set("selected", { className: ROLE, primaryKey: "role-next" });
    await Vue.nextTick();
    release!(deleted("00000000-0000-4000-8000-000000000001", "role-custom"));
    await flushPromises();
    await Vue.nextTick();
    expect(moved.navigateMock).not.toHaveBeenCalled();
    expect(moved.mounted.instance.state.values.value.selected).toEqual({ className: ROLE, primaryKey: "role-next" });
    moved.mounted.dispose();
    document.body.innerHTML = "";

    // Cleared by hand while the delete ran: an empty field is not the one this delete let go of.
    release = undefined;
    const cleared = await mountRoleDetailPanel({
      deleteAnswer: () => new Promise<RoleDeleteAnswer>((resolve) => { release = resolve; }),
    });
    await clickDetailDelete(cleared.element);
    await vi.waitFor(() => expect(release).toBeDefined());
    cleared.mounted.instance.state.set("selected", null);
    await Vue.nextTick();
    release!(deleted("00000000-0000-4000-8000-000000000001", "role-custom"));
    await flushPromises();
    await Vue.nextTick();
    expect(cleared.navigateMock).not.toHaveBeenCalled();
    cleared.mounted.dispose();
    document.body.innerHTML = "";

    release = undefined;
    const closed = await mountRoleDetailPanel({
      deleteAnswer: () => new Promise<RoleDeleteAnswer>((resolve) => { release = resolve; }),
    });
    await clickDetailDelete(closed.element);
    await vi.waitFor(() => expect(release).toBeDefined());
    closed.mounted.dispose();
    release!(deleted("00000000-0000-4000-8000-000000000001", "role-custom"));
    await flushPromises();
    await Vue.nextTick();
    expect(closed.navigateMock).not.toHaveBeenCalled();
  }, 40_000);

  it("delegates header back to host navigateBack with catalogPath", async () => {
    const { element, navigateMock, navigateBackMock } = await mountRoleDetailPanel();

    await vi.waitFor(() => {
      expect(element.querySelector<HTMLButtonElement>(".sdk-page-header-back")).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>(".sdk-page-header-back")!.click();

    expect(navigateBackMock).toHaveBeenCalledWith("/permissions/roles", navigateMock);
    expect(navigateMock).not.toHaveBeenCalled();
  }, 20_000);

  it("disables role create and role detail edit/assign buttons with Java's localized reason when management permission is refused", async () => {
    const reason = "需要「角色管理」的更改权限。";
    const list = await mountRolesListPanel({ createUnavailableReason: reason });
    await vi.waitFor(() => {
      const createBtn = list.element.querySelector<HTMLButtonElement>('[data-test="create-role-btn"]');
      expect(createBtn?.disabled).toBe(true);
      expect(createBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
    }, { timeout: 5000 });

    const detail = await mountRoleDetailPanel({ saveUnavailableReason: reason });
    await vi.waitFor(() => {
      const editBtn = detail.element.querySelector<HTMLButtonElement>('[data-test="edit-meta-btn"]');
      const addPoliciesBtn = detail.element.querySelector<HTMLButtonElement>('[data-test="add-policies-btn"]');
      const removePolicyBtn = detail.element.querySelector<HTMLButtonElement>('[data-test="remove-policy-btn"]');
      expect(editBtn?.disabled).toBe(true);
      expect(editBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
      expect(addPoliciesBtn?.disabled).toBe(true);
      expect(addPoliciesBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
      expect(removePolicyBtn?.disabled).toBe(true);
      expect(removePolicyBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
    }, { timeout: 5000 });
  }, 20_000);
});
