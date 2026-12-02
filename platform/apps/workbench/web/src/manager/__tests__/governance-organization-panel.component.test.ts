import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/workbench-ui/i18n";
import publicEn from "@ontomato/workbench-ui/locales/en";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "../../../../../../../ontomato/packages/platform-shell/src/panel-host";
import { components as sdkComponents } from "../../../../../../../ontomato/packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "../../../../../../../ontomato/packages/platform-web/src/panel-module";
import orgPanelSource from "../../../../../../packages/platform-admin-enterprise/resources/builtin-panels/governance-organization/panel.json";
import orgPanelHtml from "../../../../../../packages/platform-admin-enterprise/resources/builtin-panels/governance-organization/panel.html?raw";
import orgPanelModule from "../../../../../../packages/platform-admin-enterprise/resources/builtin-panels/governance-organization/panel.mjs?raw";

/*
 * 治理层「组织架构」内置面板（builtin-product-governance-organization）真实渲染与交互回归测试：
 * - 左侧 ObjectTree 父子组织树、自动选中根组织、节点收起展开与切换部门联动
 * - 右侧工作区「成员」「岗位」「组织权限」页签切换，直属成员锁定状态/点击岗位标签、合并组织权限表与岗位表
 * - 标准弹窗：新建/编辑组织、添加成员、新建/编辑岗位、设置角色（仅显示角色段）、设置数据范围（仅显示范围段）、有效权限只读视图
 * - 未保存修改关闭弹窗拦截（confirmLeaveUnsaved）与窄容器 @container 布局约束
 */

const STAMP = "2026-11-24T00:00:00.000Z";

function buildExpandedPanel() {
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
            : { source: "input" as const, input: "target", objectType: id },
          input:
            op === "orgUnits.addMember"
              ? [{ name: "userId", label: "用户", required: true, schema: { type: "string" } }]
              : op === "orgMemberships.setLocked"
                ? [{ name: "locked", label: "锁定", required: true, schema: { type: "boolean" } }]
                : [],
        })),
      },
    ]),
  );

  const { state, members, ...decl } = orgPanelSource.manifest;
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

const ORG_UNITS = [
  {
    primaryKey: "org-root",
    className: "platform:OrgUnit",
    label: "e2e-公司",
    fields: {
      parentId: "0",
      code: "ORG-ROOT",
      description: "总公司",
      sort: 0,
      path: ["e2e-公司"],
      depth: 0,
      memberCount: 1,
      positionCount: 0,
      grantCount: 1,
    },
  },
  {
    primaryKey: "org-rd",
    className: "platform:OrgUnit",
    label: "e2e-研发部",
    fields: {
      parentId: "org-root",
      parent: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
      code: "ORG-RD",
      description: "负责核心产品研发",
      sort: 1,
      path: ["e2e-公司", "e2e-研发部"],
      depth: 1,
      memberCount: 2,
      positionCount: 1,
      grantCount: 1,
    },
  },
  {
    primaryKey: "org-fe",
    className: "platform:OrgUnit",
    label: "e2e-前端组",
    fields: {
      parentId: "org-rd",
      parent: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
      code: "ORG-FE",
      description: "",
      sort: 2,
      path: ["e2e-公司", "e2e-研发部", "e2e-前端组"],
      depth: 2,
      memberCount: 0,
      positionCount: 0,
      grantCount: 0,
    },
  },
];

const MEMBERS_BY_ORG: Record<string, unknown[]> = {
  "org-root": [
    {
      primaryKey: "org-root:u-alice",
      className: "platform:OrgMembership",
      label: "张三 (alice)",
      subtitle: "e2e-公司",
      fields: {
        orgId: "org-root",
        userId: "u-alice",
        user: { kind: "reference", className: "platform:User", primaryKey: "u-alice", label: "张三 (alice)" },
        locked: true,
        positions: [],
        positionCount: 0,
      },
      tones: { locked: "warning", user: "warning" },
    },
  ],
  "org-rd": [
    {
      primaryKey: "org-rd:u-bob",
      className: "platform:OrgMembership",
      label: "李四 (bob)",
      subtitle: "e2e-研发部",
      fields: {
        orgId: "org-rd",
        userId: "u-bob",
        user: { kind: "reference", className: "platform:User", primaryKey: "u-bob", label: "李四 (bob)" },
        locked: false,
        positions: [{ kind: "reference", className: "platform:OrgPosition", primaryKey: "pos-lead", label: "研发负责人" }],
        positionCount: 1,
      },
      tones: { locked: "default", user: "default" },
      tags: { positions: ["研发负责人"] },
    },
    {
      primaryKey: "org-rd:u-carol",
      className: "platform:OrgMembership",
      label: "王五 (carol)",
      subtitle: "e2e-研发部",
      fields: {
        orgId: "org-rd",
        userId: "u-carol",
        user: { kind: "reference", className: "platform:User", primaryKey: "u-carol", label: "王五 (carol)" },
        locked: true,
        positions: [],
        positionCount: 0,
      },
      tones: { locked: "warning", user: "warning" },
    },
  ],
  "org-fe": [],
};

const GRANTS_BY_ORG: Record<string, unknown[]> = {
  "org-root": [
    {
      primaryKey: "organization:org-root",
      className: "platform:OrgGrant",
      label: "e2e-公司直属成员",
      subtitle: "organization",
      fields: {
        grantType: "organization",
        sourceId: "org-root",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
        recipientDisplay: { kind: "json", value: { label: "e2e-公司直属成员", inherited: false, source: "e2e-公司" } },
        roles: [],
        scopes: { kind: "json", value: [] },
      },
    },
    {
      primaryKey: "subtree:org-root",
      className: "platform:OrgGrant",
      label: "e2e-公司及所有下级组织成员",
      subtitle: "subtree",
      fields: {
        grantType: "subtree",
        sourceId: "org-root",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
        recipientDisplay: { kind: "json", value: { label: "e2e-公司及所有下级组织成员", inherited: false, source: "e2e-公司" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-emp", label: "普通员工" }],
        scopes: { kind: "json", value: [{ scopeType: "self_descendants" }] },
      },
      tags: { roles: ["普通员工"], scopes: ["所在组织的下级组织（不含本组织）"] },
    },
  ],
  "org-rd": [
    {
      primaryKey: "organization:org-rd",
      className: "platform:OrgGrant",
      label: "e2e-研发部直属成员",
      subtitle: "organization",
      fields: {
        grantType: "organization",
        sourceId: "org-rd",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
        recipientDisplay: { kind: "json", value: { label: "e2e-研发部直属成员", inherited: false, source: "e2e-研发部" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-dev", label: "研发工程师" }],
        scopes: { kind: "json", value: [] },
      },
      tags: { roles: ["研发工程师"] },
    },
    {
      primaryKey: "subtree:org-rd",
      className: "platform:OrgGrant",
      label: "e2e-研发部及所有下级组织成员",
      subtitle: "subtree",
      fields: {
        grantType: "subtree",
        sourceId: "org-rd",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
        recipientDisplay: { kind: "json", value: { label: "e2e-研发部及所有下级组织成员", inherited: false, source: "e2e-研发部" } },
        roles: [],
        scopes: { kind: "json", value: [] },
      },
    },
    {
      primaryKey: "subtree:org-root",
      className: "platform:OrgGrant",
      label: "e2e-公司及所有下级组织成员",
      subtitle: "subtree",
      fields: {
        grantType: "subtree",
        sourceId: "org-root",
        inherited: true,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
        recipientDisplay: { kind: "json", value: { label: "e2e-公司及所有下级组织成员", inherited: true, source: "e2e-公司" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-emp", label: "普通员工" }],
        scopes: { kind: "json", value: [{ scopeType: "self_descendants" }] },
      },
      tags: { roles: ["普通员工"], scopes: ["所在组织的下级组织（不含本组织）"] },
    },
  ],
};

const POSITIONS_BY_ORG: Record<string, unknown[]> = {
  "org-root": [],
  "org-rd": [
    {
      primaryKey: "pos-lead",
      className: "platform:OrgPosition",
      label: "研发负责人",
      subtitle: "e2e-公司 / e2e-研发部",
      fields: {
        orgId: "org-rd",
        description: "负责研发部日常管理",
        assignees: [{ kind: "reference", className: "platform:User", primaryKey: "u-bob", label: "李四 (bob)" }],
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-mgr", label: "部门经理" }],
        scopes: { kind: "json", value: [{ scopeType: "self_subtree" }] },
      },
      tags: {
        assignees: ["李四 (bob)"],
        roles: ["部门经理"],
        scopes: ["所在组织及下级"],
      },
    },
  ],
};

function makeFormDescription(kind: string, targetKey: string | null) {
  if (kind === "unit") {
    return {
      fields: [
        { path: "/name", label: "组织名称", control: { kind: "text" }, valueSchema: { type: "string" }, required: true, readOnly: false },
        { path: "/code", label: "组织编码", control: { kind: "text" }, valueSchema: { type: "string" }, required: false, readOnly: !targetKey },
      ],
      values: targetKey ? { name: "e2e-研发部", code: "ORG-RD" } : { name: "", code: "" },
      errors: [],
      save: { method: targetKey ? "PUT" : "POST", path: "/api/panel/governance/org-units", bodySchema: { type: "object" } },
    };
  }
  if (kind === "position") {
    return {
      fields: [
        { path: "/name", label: "岗位名称", control: { kind: "text" }, valueSchema: { type: "string" }, required: true, readOnly: false },
        { path: "/description", label: "描述", control: { kind: "text", multiline: true }, valueSchema: { type: "string" }, required: false, readOnly: false },
      ],
      values: targetKey ? { name: "研发负责人", description: "负责研发部日常管理" } : { name: "", description: "" },
      errors: [],
      save: { method: targetKey ? "PUT" : "POST", path: "/api/panel/governance/org-positions", bodySchema: { type: "object" } },
    };
  }
  return {
    sections: [
      { key: "roles", title: "授予角色" },
      { key: "scopes", title: "共享数据范围" },
    ],
    fields: [
      {
        path: "/roleIds",
        label: "授予角色",
        section: "roles",
        control: {
          kind: "select",
          multiple: true,
          options: [{ value: "r-dev", label: "研发工程师", description: null, disabled: false, disabledReason: null }],
        },
        valueSchema: { type: "array", items: { type: "string" } },
        required: false,
        readOnly: false,
      },
      {
        path: "/relativeTypes",
        label: "按所在组织",
        section: "scopes",
        control: {
          kind: "select",
          multiple: true,
          options: [{ value: "self_subtree", label: "所在组织及下级", description: null, disabled: false, disabledReason: null }],
        },
        valueSchema: { type: "array", items: { type: "string" } },
        required: false,
        readOnly: false,
      },
    ],
    values: { roleIds: ["r-dev"], relativeTypes: ["self_subtree"] },
    errors: [],
    save: { method: "PUT", path: "/api/panel/governance/org-grants", bodySchema: { type: "object" } },
  };
}

const cleanups: Array<() => void> = [];

beforeAll(async () => {
  await useTemplateCompiler();
  installWorkbenchI18n({
    supported: ["zh-CN", "en"],
    defaultLocale: "zh-CN",
    initialLocale: "zh-CN",
    switchEnabled: false,
    save: null,
    messages: { "zh-CN": publicEn, en: publicEn },
    elementLocale: () => zhCn,
  });
});

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  for (const fn of cleanups.splice(0)) fn();
  document.body.innerHTML = "";
});

async function mountOrganizationPanel(options?: { confirmLeaveUnsaved?: () => Promise<boolean> }) {
  const { manifest, projections } = buildExpandedPanel();
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const confirmLeaveMock = options?.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);
  const { element, template } = codedPanelTarget(orgPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;
  const readSlots: string[] = [];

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
      pageKey: "permissions-organization",
      url: () => "/permissions/organization",
      label: () => "组织架构",
      initial: { policiesPath: "/permissions/policies" },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: () => {},
      confirmLeaveUnsaved: confirmLeaveMock,
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-organization" },
    messages: orgPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async () => ({ decision: "cancel" as const }),
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      post: async () => ({}),
      get: async () => ({}),
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if (!("operations" in request && request.operations === true)) {
        readSlots.push(slot);
      }
      if ("operations" in request && request.operations === true) {
        if (slot === "orgHeader") {
          return {
            status: "ready",
            value: {
              delete: {
                handlerRef: "orgUnits.delete",
                label: "删除",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: "orgUnits.delete" },
              },
            } as never,
          };
        }
        if (slot === "membersList") {
          return {
            status: "ready",
            value: {
              lockMember: {
                handlerRef: "orgMemberships.setLocked",
                label: "锁定",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { locked: { type: "boolean" } } },
                resultSchema: { type: "object" },
              },
              unlockMember: {
                handlerRef: "orgMemberships.setLocked",
                label: "解锁",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { locked: { type: "boolean" } } },
                resultSchema: { type: "object" },
              },
              removeMember: {
                handlerRef: "orgMemberships.remove",
                label: "移出本组织",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: "orgMemberships.remove" },
              },
            } as never,
          };
        }
        if (slot === "positionsList") {
          return {
            status: "ready",
            value: {
              deletePosition: {
                handlerRef: "orgPositions.delete",
                label: "删除",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: "orgPositions.delete" },
              },
            } as never,
          };
        }
        if (slot === "addMemberSubmit") {
          return {
            status: "ready",
            value: {
              addMember: {
                handlerRef: "orgUnits.addMember",
                label: "添加成员",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { userId: { type: "string" } }, required: ["userId"] },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        if (slot.endsWith("Form")) {
          const objType = slot.includes("Position")
            ? "platform:OrgPosition"
            : slot.includes("grant")
              ? "platform:OrgGrant"
              : "platform:OrgUnit";
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${objType}.save`,
                label: "保存",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      const dataName = "dataName" in request ? request.dataName : "";
      const inputs = (request.inputs ?? {}) as Record<string, unknown>;
      const targetKey =
        ((inputs.target as { primaryKey?: string } | undefined)?.primaryKey)
        ?? ((request as { selection?: { primaryKey?: string } }).selection?.primaryKey)
        ?? null;

      if (slot === "unitsList" && dataName === "rows") {
        return { status: "ready", value: ORG_UNITS as never };
      }
      if ((slot === "orgHeader" || slot === "orgDescription") && dataName === "record") {
        const found = ORG_UNITS.find((u) => u.primaryKey === targetKey);
        return found ? { status: "ready", value: found as never } : { status: "empty" };
      }
      if (slot === "membersList" && dataName === "rows") {
        const rows = MEMBERS_BY_ORG[targetKey ?? ""] ?? [];
        return rows.length ? { status: "ready", value: rows as never } : { status: "empty" };
      }
      if (slot === "commonGrantsList" && dataName === "rows") {
        const rows = GRANTS_BY_ORG[targetKey ?? ""] ?? [];
        return rows.length ? { status: "ready", value: rows as never } : { status: "empty" };
      }
      if (slot === "positionsList" && dataName === "rows") {
        const rows = POSITIONS_BY_ORG[targetKey ?? ""] ?? [];
        return rows.length ? { status: "ready", value: rows as never } : { status: "empty" };
      }
      if ((slot === "createUnitForm" || slot === "editUnitForm") && (dataName === "createForm" || dataName === "form")) {
        return { status: "ready", value: makeFormDescription("unit", slot === "editUnitForm" ? targetKey : null) as never };
      }
      if ((slot === "createPositionForm" || slot === "editPositionForm") && (dataName === "createForm" || dataName === "form")) {
        return { status: "ready", value: makeFormDescription("position", slot === "editPositionForm" ? targetKey : null) as never };
      }
      if (slot === "grantHeader" && dataName === "record") {
        return {
          status: "ready",
          value: { primaryKey: targetKey ?? "organization:org-rd", className: "platform:OrgGrant", label: "e2e-研发部直属成员", fields: {} } as never,
        };
      }
      if ((slot === "grantRolesForm" || slot === "grantScopesForm") && dataName === "form") {
        return { status: "ready", value: makeFormDescription("grant", targetKey) as never };
      }
      if (slot === "memberCandidatePicker" && dataName === "options") {
        return {
          status: "ready",
          value: { options: [{ primaryKey: "u-dave", value: "u-dave", label: "赵六 (dave)", description: "dave" }], total: 1 } as never,
        };
      }
      if (slot === "userEffectiveHeader" && dataName === "record") {
        return {
          status: "ready",
          value: { primaryKey: targetKey ?? "u-bob", className: "platform:User", label: "李四 (bob)", subtitle: "bob", fields: {} } as never,
        };
      }
      if (slot === "userEffectivePermissions" && dataName === "record") {
        return {
          status: "ready",
          value: {
            primaryKey: targetKey ?? "u-bob",
            className: "platform:User",
            label: "李四 (bob)",
            subtitle: "bob",
            fields: {
              directRoles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-dev", label: "研发工程师" }],
              organizationRoleGrants: ["部门经理 — 岗位 e2e-公司 / e2e-研发部 / 研发负责人 的成员"],
              effectiveRoles: [
                { kind: "reference", className: "platform:Role", primaryKey: "r-dev", label: "研发工程师" },
                { kind: "reference", className: "platform:Role", primaryKey: "r-mgr", label: "部门经理" },
              ],
              organizationPaths: ["e2e-公司 / e2e-研发部"],
              positionPaths: ["e2e-公司 / e2e-研发部 / 研发负责人"],
              entryPermissions: ["permissions/organization"],
              objectPermissions: ["PANEL · USE · member-profile"],
              directRoleCount: 1,
              orgRoleGrantCount: 1,
              effectiveRoleCount: 2,
              entryPermissionCount: 2,
              managementOperationCount: 1,
              orgShareCount: 1,
              subjectDataFullAccess: false,
              managedOrgDataFullAccess: false,
              effectiveDataFullAccess: false,
              sourceExplanation: "这些权限由 DataRAG 按执行时的同一规则计算。",
            },
            fieldLabels: {
              directRoles: "直属角色",
              organizationRoleGrants: "组织角色授权",
              effectiveRoles: "最终生效角色",
              organizationPaths: "组织路径",
              positionPaths: "岗位路径",
              entryPermissions: "入口权限",
              objectPermissions: "对象权限",
              directRoleCount: "直接角色数",
              orgRoleGrantCount: "组织角色授权数",
              effectiveRoleCount: "生效角色数",
              entryPermissionCount: "入口权限数",
              managementOperationCount: "管理操作数",
              orgShareCount: "组织数据共享数",
              subjectDataFullAccess: "主体授权全量访问",
              managedOrgDataFullAccess: "组织共享全量访问",
              effectiveDataFullAccess: "最终生效全量访问",
              sourceExplanation: "权限计算",
            },
          } as never,
        };
      }
      if (slot === "userEffectiveOrgShares" && dataName === "rows") {
        return {
          status: "ready",
          value: [
            {
              primaryKey: "position:pos-lead:self_subtree:org-rd:",
              label: "所在组织及下级组织的成员",
              subtitle: "岗位 e2e-公司 / e2e-研发部 / 研发负责人 的成员",
              fields: {
                sourceOrganization: "e2e-公司 / e2e-研发部",
                recipient: "岗位 e2e-公司 / e2e-研发部 / 研发负责人 的成员",
                shareScope: "所在组织及下级组织的成员",
                shareBase: "e2e-公司 / e2e-研发部",
                coveredOrganizations: ["e2e-公司 / e2e-研发部", "e2e-公司 / e2e-研发部 / e2e-前端组"],
                coveredUsers: 3,
                roleContributions: ["研发工程师 (贡献人数：2) — Order — region = '华东'"],
              },
            },
          ] as never,
        };
      }
      if (slot === "userEffectiveManagementOperations" && dataName === "rows") {
        return {
          status: "ready",
          value: [
            {
              primaryKey: "api-1",
              label: "查询组织架构",
              subtitle: "position-management",
              fields: {
                name: "查询组织架构",
                access: "READ",
                id: "organization.read",
              },
            },
          ] as never,
        };
      }
      if (slot === "userEffectiveDataPermissions" && dataName === "rows") {
        return {
          status: "ready",
          value: [
            {
              primaryKey: "Order",
              label: "销售订单",
              fields: {
                className: "Order",
                classLabel: "销售订单",
                fullData: false,
                rowScopeSummary: "行过滤条件：2 条",
                rowFilter: ["owner_id = $user", "region = '华东'"],
                columnScopeSummary: "可见：3 · 仅可分组：1",
                columnDetails: ["订单号 (order_no) · 1 — 可见"],
                scopeExplanation: "执行时使用的数据权限，已合并主体授权和组织共享。",
              },
            },
          ] as never,
        };
      }
      if (slot === "userEffectiveSubjectDataPermissions" && dataName === "rows") {
        return {
          status: "ready",
          value: [
            {
              primaryKey: "Order",
              label: "销售订单",
              fields: {
                className: "Order",
                classLabel: "销售订单",
                fullData: false,
                rowScopeSummary: "行过滤条件：1 条",
                rowFilter: ["owner_id = $user"],
                columnScopeSummary: "可见：2 · 仅可分组：0",
                columnDetails: ["订单号 (order_no) · 1 — 可见"],
                scopeExplanation: "直接角色和组织角色的数据授权并集。",
              },
            },
          ] as never,
        };
      }
      if (slot === "userEffectiveManagedDataPermissions" && dataName === "rows") {
        return {
          status: "ready",
          value: [
            {
              primaryKey: "Order",
              label: "销售订单",
              fields: {
                className: "Order",
                classLabel: "销售订单",
                fullData: false,
                rowScopeSummary: "行过滤条件：1 条",
                rowFilter: ["region = '华东'"],
                columnScopeSummary: "可见：1 · 仅可分组：1",
                columnDetails: ["区域 (region) · 2 — 仅可分组"],
                scopeExplanation: "共享给此成员的组织数据行。",
              },
            },
          ] as never,
        };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(orgPanelModule, {
    vue: Vue as unknown as Record<string, unknown>,
    "@ontomato/sdk/panel": panelSdk as unknown as Record<string, unknown>,
  });

  cleanups.push(() => {
    mounted?.dispose();
    element.remove();
  });

  await vi.waitFor(
    async () => {
      await flushPromises();
      await Vue.nextTick();
      expect(element.textContent).toContain("e2e-公司");
      expect(element.textContent).toContain("e2e-研发部");
      expect(element.textContent).toContain("ORG-ROOT");
      expect(element.textContent).toContain("编辑");
      expect(element.textContent).toContain("删除");
    },
    { timeout: 4000 },
  );

  return { element, mounted: mounted!, navigateMock, confirmLeaveMock, readSlots };
}

describe("治理层「组织架构」内置面板渲染与交互", () => {
  it("渲染 ObjectTree 父子组织树、自动选中根组织，节点可收起展开且切部门联动右侧详情", async () => {
    const { element, mounted, readSlots } = await mountOrganizationPanel();

    // ObjectTree 使用父子层级模式，行内缩进体现 depth，默认全部展开
    const treeRows = () => [...element.querySelectorAll<HTMLElement>(".fui-path-tree-row--hierarchy")];
    const rows = treeRows();
    expect(rows).toHaveLength(3);
    expect(rows[0]!.style.paddingLeft).toBe("6px");
    expect(rows[1]!.style.paddingLeft).toBe("24px");
    expect(rows[2]!.style.paddingLeft).toBe("42px");
    // 组织树节点只显示名称，不渲染编码副标题；编码仅在右侧页头展示
    expect(element.querySelectorAll(".fui-path-tree-subtitle")).toHaveLength(0);
    expect(rows.map((r) => r.textContent?.trim())).toEqual(["e2e-公司", "e2e-研发部", "e2e-前端组"]);

    // 首屏自动选中根组织，展示其直属成员（已锁定：仅允许查看有效权限与解锁，不可移出）
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("ORG-ROOT");
        expect(element.textContent).toContain("张三 (alice)");
        expect(element.textContent).toContain("已锁定");
        expect(element.textContent).toContain("解锁");
        expect(element.textContent).not.toContain("移出本组织");
      },
      { timeout: 5000 },
    );

    // 点节点名选中子部门 e2e-研发部（含未锁定的李四与已锁定的王五，展示锁定/解锁与移出本组织）
    rows[1]!.querySelector<HTMLElement>(".fui-path-tree-body")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("ORG-RD");
        expect(element.textContent).toContain("负责核心产品研发");
        expect(element.textContent).toContain("李四 (bob)");
        expect(element.textContent).toContain("研发负责人");
        expect(element.textContent).toContain("锁定");
        expect(element.textContent).toContain("移出本组织");
      },
      { timeout: 5000 },
    );

    // 根节点三角只收起/展开，不改变当前选中组织
    rows[0]!.querySelector<HTMLElement>(".fui-path-tree-toggle")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(treeRows()).toHaveLength(1);
    expect((mounted.instance.state.values.value.selectedOrg as { primaryKey: string } | null)?.primaryKey).toBe("org-rd");
    treeRows()[0]!.querySelector<HTMLElement>(".fui-path-tree-toggle")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(treeRows()).toHaveLength(3);

    // 未切入「岗位」或「组织权限」页签时不预读对应表
    expect(readSlots).not.toContain("commonGrantsList");
    expect(readSlots).not.toContain("positionsList");
  });

  it("在右侧工作区切换「成员」「岗位」「组织权限」页签，组织权限合并展示继承行且继承行无操作", async () => {
    const { element, mounted } = await mountOrganizationPanel();

    // 切到 e2e-研发部（既有本级授权又有来自 e2e-公司 的继承授权和岗位）
    mounted.instance.state.set("selectedOrg", { className: "platform:OrgUnit", primaryKey: "org-rd" });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("李四 (bob)");
      },
      { timeout: 5000 },
    );

    const tabButton = (label: string) =>
      [...element.querySelectorAll<HTMLButtonElement>(".org-tab")].find((el) => el.textContent?.trim() === label);

    // 切至「组织权限」页签：本组织规则与上级继承规则在同一张表，继承行带来源标签
    const orgPermissionsTab = tabButton("组织权限");
    expect(orgPermissionsTab).toBeDefined();
    orgPermissionsTab!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("组织公共权限");
        expect(element.textContent).toContain("e2e-研发部直属成员");
        expect(element.textContent).toContain("研发工程师");
        expect(element.textContent).toContain("继承自 e2e-公司");
        expect(element.textContent).toContain("普通员工");
        expect(element.textContent).toContain("所在组织的下级组织（不含本组织）");
        expect(element.textContent).not.toContain("继承自上级组织（只读）");
      },
      { timeout: 5000 },
    );

    // 继承行没有行操作；两条本组织规则分别显示「设置角色 / 设置数据范围」
    const inheritedRow = [...element.querySelectorAll<HTMLElement>("tr")].find((row) =>
      row.textContent?.includes("继承自 e2e-公司"),
    );
    expect(inheritedRow).toBeDefined();
    expect(inheritedRow!.textContent).not.toContain("设置角色");
    expect(inheritedRow!.textContent).not.toContain("设置数据范围");
    expect(
      [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].filter(
        (btn) => btn.textContent?.trim() === "设置角色",
      ),
    ).toHaveLength(2);
    expect(
      [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].filter(
        (btn) => btn.textContent?.trim() === "设置数据范围",
      ),
    ).toHaveLength(2);

    // 岗位表单独在「岗位」页签
    const positionsTab = tabButton("岗位");
    expect(positionsTab).toBeDefined();
    positionsTab!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("研发负责人");
        expect(element.textContent).toContain("部门经理");
        expect(element.textContent).not.toContain("组织公共权限");
      },
      { timeout: 5000 },
    );

    // 回到「组织权限」，点击「设置角色」弹窗仅展示角色段，不混入数据范围字段
    tabButton("组织权限")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("组织公共权限");
      },
      { timeout: 5000 },
    );
    const setRolesBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].find(
      (btn) => btn.textContent?.trim() === "设置角色",
    );
    expect(setRolesBtn).toBeDefined();
    setRolesBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(document.body.textContent).toContain("授予角色");
        expect(document.body.textContent).not.toContain("按所在组织");
      },
      { timeout: 5000 },
    );

    // 关闭后点击「设置数据范围」弹窗仅展示数据范围段，不混入角色字段
    mounted.instance.state.setState({ grantDialog: "", editingGrant: null });
    await flushPromises();
    await Vue.nextTick();

    const setScopeBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].find(
      (btn) => btn.textContent?.trim() === "设置数据范围",
    );
    expect(setScopeBtn).toBeDefined();
    setScopeBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(document.body.textContent).toContain("按所在组织");
        expect(document.body.textContent).not.toContain("授予角色");
      },
      { timeout: 5000 },
    );
  });

  it("支持标准弹窗新建/编辑组织、添加成员、点击岗位进入岗位编辑、查看成员有效权限并跳转权限策略", async () => {
    const { element, mounted, navigateMock } = await mountOrganizationPanel();

    mounted.instance.state.set("selectedOrg", { className: "platform:OrgUnit", primaryKey: "org-rd" });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("李四 (bob)");
      },
      { timeout: 5000 },
    );

    // 打开「添加成员」弹窗，展示 ReferencePicker 与 OperationButton
    const addMemberBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find((btn) =>
      btn.textContent?.includes("添加成员"),
    );
    expect(addMemberBtn).toBeDefined();
    addMemberBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(document.body.querySelector(".el-dialog")).not.toBeNull();
        expect(document.body.textContent).toContain("从本域已有成员中选择");
      },
      { timeout: 5000 },
    );
    mounted.instance.state.setState({ addMemberDialog: false, addingMember: null, addingMemberUserId: "" });
    await flushPromises();
    await Vue.nextTick();

    // 点击成员行里的「查看有效权限」打开只读有效权限弹窗：验证 D1b 新概览字段、4 个分段与数据权限子范围切换，并可跳往权限策略
    const viewPermBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].find(
      (btn) => btn.textContent?.trim() === "查看有效权限",
    );
    expect(viewPermBtn).toBeDefined();
    viewPermBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(document.body.textContent).toContain("最终生效角色");
        expect(document.body.textContent).toContain("permissions/organization");
        expect(document.body.textContent).toContain("PANEL · USE · member-profile");
        expect(document.body.textContent).toContain("这些权限由 DataRAG 按执行时的同一规则计算。");
        expect(document.body.textContent).toContain("前往权限策略");
      },
      { timeout: 5000 },
    );

    // 切换至「组织共享」分段
    const dialogEl = [...document.body.querySelectorAll<HTMLElement>(".el-dialog")].find((el) =>
      el.textContent?.includes("最终生效角色"),
    )!;
    expect(dialogEl).toBeDefined();
    const clickDialogSegment = (label: string) => {
      const item = [...dialogEl.querySelectorAll<HTMLElement>(".el-segmented__item")].find((el) =>
        el.textContent?.includes(label),
      );
      expect(item, `missing segment ${label}`).toBeDefined();
      item!.click();
    };
    clickDialogSegment("组织共享");
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.permissionTab).toBe("orgShares");
        expect(document.body.textContent).toContain("所在组织及下级组织的成员");
        expect(document.body.textContent).toContain("研发工程师 (贡献人数：2)");
      },
      { timeout: 5000 },
    );

    // 切换至「管理操作」分段
    clickDialogSegment("管理操作");
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.permissionTab).toBe("api");
        expect(document.body.textContent).toContain("查询组织架构");
        expect(document.body.textContent).toContain("organization.read");
      },
      { timeout: 5000 },
    );

    // 切换至「数据权限」分段并依次切换最终生效 / 主体授权 / 所管组织
    clickDialogSegment("数据权限");
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.permissionTab).toBe("data");
        expect(mounted.instance.state.values.value.permissionDataScope).toBe("effective");
        expect(document.body.textContent).toContain("执行时使用的数据权限，已合并主体授权和组织共享。");
      },
      { timeout: 5000 },
    );

    clickDialogSegment("主体授权");
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.permissionDataScope).toBe("subject");
        expect(document.body.textContent).toContain("直接角色和组织角色的数据授权并集。");
      },
      { timeout: 5000 },
    );

    clickDialogSegment("所管组织");
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.permissionDataScope).toBe("managed");
        expect(document.body.textContent).toContain("共享给此成员的组织数据行。");
      },
      { timeout: 5000 },
    );

    const goPoliciesBtn = [...document.body.querySelectorAll<HTMLButtonElement>("button")].find((btn) =>
      btn.textContent?.includes("前往权限策略"),
    );
    goPoliciesBtn!.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/policies");

    // 点击成员持有的岗位按钮直接打开该岗位的编辑弹窗
    const posTagBtn = [...element.querySelectorAll<HTMLButtonElement>(".org-position-btn")].find(
      (btn) => btn.textContent?.trim() === "研发负责人",
    );
    expect(posTagBtn).toBeDefined();
    posTagBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.positionDialog).toBe("edit");
        expect((mounted.instance.state.values.value.editingPosition as { primaryKey: string } | null)?.primaryKey).toBe("pos-lead");
        expect(document.body.textContent).toContain("编辑组织岗位");
      },
      { timeout: 5000 },
    );
  });

  it("表单弹窗（组织/岗位/授权）有未保存修改时经 :before-close 守卫拦截，取消离开保住草稿与弹窗可见态，确认离开才关闭", async () => {
    let allowLeave = false;
    const confirmLeaveUnsaved = vi.fn().mockImplementation(async () => allowLeave);
    const { element, mounted } = await mountOrganizationPanel({ confirmLeaveUnsaved });

    const visibleOverlay = () =>
      [...document.body.querySelectorAll<HTMLElement>(".el-overlay")].find(
        (overlay) => overlay.style.display !== "none",
      ) ?? null;
    const visibleDialog = () => visibleOverlay()?.querySelector<HTMLElement>(".el-dialog") ?? null;

    // 1. 组织编辑弹窗：变脏后分别尝试右上角叉号、遮罩点击与 Escape，取消离开均保持打开且输入内容不丢
    const editBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find(
      (btn) => btn.textContent?.trim() === "编辑",
    );
    expect(editBtn).toBeDefined();
    editBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(visibleDialog()?.querySelector("input")).not.toBeNull();
      },
      { timeout: 5000 },
    );

    const input = visibleDialog()!.querySelector<HTMLInputElement>("input")!;
    input.value = "已修改但未保存的组织名";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    // 1a. 右上角叉号
    const closeBtn = visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!;
    closeBtn.click();
    await flushPromises();
    await Vue.nextTick();

    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(1);
    expect(mounted.instance.state.values.value.unitDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("已修改但未保存的组织名");

    // 1b. 遮罩点击（Element Plus useSameTarget 需要 mousedown + mouseup + click 落在同一个遮罩目标上）
    const overlayMask = visibleOverlay()!.querySelector<HTMLElement>(".el-overlay-dialog") ?? visibleOverlay()!;
    overlayMask.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    overlayMask.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    overlayMask.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(2);
    expect(mounted.instance.state.values.value.unitDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("已修改但未保存的组织名");

    // 1c. Escape 键（Element Plus FocusTrap / useModal 监听 keydown Escape）
    visibleDialog()!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(3);
    expect(mounted.instance.state.values.value.unitDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("已修改但未保存的组织名");

    // 再次点击关闭并同意放弃 -> 只弹窗确认一次并干净关闭
    allowLeave = true;
    closeBtn.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        await Vue.nextTick();
        expect(mounted.instance.state.values.value.unitDialog).toBe("");
      },
      { timeout: 5000 },
    );
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(4);

    // 2. 岗位编辑弹窗：经 :before-close 拦截（取消离开不关闭）
    allowLeave = false;
    mounted.instance.state.setState({
      selectedOrg: { className: "platform:OrgUnit", primaryKey: "org-rd" },
      positionDialog: "edit",
      editingPosition: { className: "platform:OrgPosition", primaryKey: "pos-lead" },
    });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(visibleDialog()?.textContent).toContain("编辑组织岗位");
        expect(visibleDialog()?.querySelector("input")).not.toBeNull();
      },
      { timeout: 5000 },
    );
    const posInput = visibleDialog()!.querySelector<HTMLInputElement>("input")!;
    posInput.value = "未保存的岗位名";
    posInput.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(5);
    expect(mounted.instance.state.values.value.positionDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("未保存的岗位名");

    // 确认放弃后关闭
    allowLeave = true;
    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        await Vue.nextTick();
        expect(mounted.instance.state.values.value.positionDialog).toBe("");
      },
      { timeout: 5000 },
    );
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(6);

    // 3. 授权弹窗（无未保存改动时直接经 :before-close 关闭，不弹确认）
    mounted.instance.state.setState({
      grantDialog: "roles",
      editingGrant: { className: "platform:OrgGrant", primaryKey: "organization:org-rd" },
    });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(visibleDialog()?.textContent).toContain("授予角色");
      },
      { timeout: 5000 },
    );
    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        await Vue.nextTick();
        expect(mounted.instance.state.values.value.grantDialog).toBe("");
      },
      { timeout: 5000 },
    );
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(6);
  });
});
