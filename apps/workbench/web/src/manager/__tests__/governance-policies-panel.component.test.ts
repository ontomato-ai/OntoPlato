import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { panelFormDescriptionSchema, panelRowOperationKey } from "@ontomato/contracts/panel-projection";
import {
  policyConfigurationValuesSchema,
  type ManagementOperationCatalog,
  type PolicyEntryTree,
  type PolicyObjectCatalog,
} from "@ontomato/contracts/policy-configuration";
import {
  DELETE_PERMISSION_POLICY,
  PERMISSION_POLICY,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "@ontomato/panel-runtime";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "@ontomato/panel-runtime";
import policiesPanelSource from "../../../../../../packages/builtin-panels/governance/governance-policies/panel.json";
import policiesPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-policies/panel.html?raw";
import policiesPanelModule from "../../../../../../packages/builtin-panels/governance/governance-policies/panel.mjs?raw";
import policyDetailPanelSource from "../../../../../../packages/builtin-panels/governance/governance-policy-detail/panel.json";
import policyDetailPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-policy-detail/panel.html?raw";
import policyDetailPanelModule from "../../../../../../packages/builtin-panels/governance/governance-policy-detail/panel.mjs?raw";

/*
 * 治理层「权限策略」双入口内置面板组件级回归测试：
 * 1) 目录面板（builtin-product-governance-policies）：
 *    - 每页 20 条分页查询与搜索、类型标签、描述列、角色数/子策略数
 *    - 点击表格行与行尾「编辑」按钮跳转 `/permissions/policies/detail?selected=<id>`
 *    - 创建弹窗单向 :model-value + :before-close 守卫、创建成功后关闭并跳转新建策略详情页
 *    - 行尾删除（permissionPolicies.delete, target:{row:true}）与含子策略属主禁用态
 * 2) 详情面板（builtin-product-governance-policy-detail）：
 *    - postType=1（接口策略）：单表单渲染基本信息 + 管理操作（按属主分组展示「查看 / 更改」分类与分组快捷切换）；单次 save 提交
 *    - postType=2（对象策略）：双栏数据类列表与列/行徽章、切换 selectedClass 渲染对应类 fieldPermissions
 *      与 rowPermission、全局批量设列权跳过主键锁定行（disabled:true）、切类保留草稿与单次 save、
 *      返回未保存守卫与删除成功清空草稿直返目录
 */

const STAMP = "2026-11-24T00:00:00.000Z";

interface MockPolicy {
  id: string;
  postName: string;
  postType: 1 | 2 | 3;
  postDesc: string;
  roleCount: number;
  childCount: number;
  fullData?: boolean;
  deleteUnavailableReason?: string;
  managementOperations: string[];
  entryIds?: string[];
  panelGrants?: Record<string, string>;
  projectionGrants?: Record<string, string>;
  agentGrants?: Record<string, string>;
  actionGrants?: Array<{ actionId: string; scopeKind: string; className: string; field: string }>;
  actionEditGrants?: Record<string, string>;
  workflowGrants?: Record<string, string>;
  dataPermissions: Record<string, { fieldPermissions: Record<string, number>; rowPermission: string }>;
}

function makeInitialPolicies(): MockPolicy[] {
  const rows: MockPolicy[] = [
    {
      id: "policy-api-parent",
      postName: "平台运营基础策略",
      postType: 1,
      postDesc: "包含基础只读管理操作权限，且下挂子策略用于校验删除禁用",
      roleCount: 3,
      childCount: 2,
      deleteUnavailableReason: "该权限策略下存在子策略，请先移除子策略",
      managementOperations: ["authorization.policies.read"],
      dataPermissions: {},
    },
    {
      id: "policy-data-sales",
      postName: "华东销售数据策略",
      postType: 2,
      postDesc: "按大区限制订单行级权限与客户敏感字段列权",
      roleCount: 2,
      childCount: 0,
      managementOperations: [],
      dataPermissions: {
        SalesOrder: {
          fieldPermissions: {
            id: 0,
            orderNo: 1,
            amount: 2,
            "amount.sum": 1,
          },
          rowPermission: "region = '${org.region}'",
        },
        CustomerProfile: {
          fieldPermissions: {
            customerId: 0,
            customerName: 0,
            phone: 0,
          },
          rowPermission: "",
        },
      },
    },
    {
      id: "policy-api-leaf",
      postName: "审计查询策略",
      postType: 1,
      postDesc: "仅用于审计日志查看",
      roleCount: 0,
      childCount: 0,
      managementOperations: ["records.audit.read"],
      dataPermissions: {},
    },
  ];
  for (let i = 4; i <= 25; i += 1) {
    rows.push({
      id: `policy-extra-${String(i).padStart(2, "0")}`,
      postName: `扩展策略-${String(i).padStart(2, "0")}`,
      postType: i % 2 === 0 ? 1 : 2,
      postDesc: `第 ${i} 条权限策略描述`,
      roleCount: i % 4,
      childCount: 0,
      managementOperations: [],
      dataPermissions: {},
    });
  }
  return rows;
}

function toPolicyRecord(policy: MockPolicy) {
  return {
    primaryKey: policy.id,
    className: PERMISSION_POLICY,
    label: policy.postName,
    subtitle: policy.postDesc,
    fields: {
      postName: policy.postName,
      postType: policy.postType,
      postTypeLabel: policy.postType === 2 ? "数据权限" : "API 和菜单权限",
      postDesc: policy.postDesc,
      roleCount: policy.roleCount,
      childCount: policy.childCount,
      permissionSummary: {
        kind: "json",
        value: {
          managementOperationCount: policy.managementOperations.length,
          objectGrantCount: (policy.entryIds?.length ?? 0) + Object.keys(policy.panelGrants ?? {}).length,
          dataRuleCount: Object.keys(policy.dataPermissions).length,
          fullData: policy.fullData === true,
          entryGaps: [],
        },
      },
    },
    tones: {
      postTypeLabel: policy.postType === 2 ? "warning" : "info",
    },
  };
}

function makeCreateFormDescription() {
  return {
    fields: [
      {
        path: "/postName",
        label: "策略名称",
        control: { kind: "text", multiline: false, maxLength: 64 },
        valueSchema: { type: "string" },
        required: true,
        readOnly: false,
      },
      {
        path: "/postType",
        label: "策略类型",
        control: {
          kind: "select",
          multiple: false,
          presentation: "radio",
          options: [
            { value: 1, label: "API 和菜单权限", description: null, disabled: false, disabledReason: null },
            { value: 2, label: "数据权限", description: null, disabled: false, disabledReason: null },
          ],
        },
        valueSchema: { type: "number" },
        required: true,
        readOnly: false,
      },
      {
        path: "/postDesc",
        label: "描述",
        control: { kind: "text", multiline: true, rows: 3, maxLength: 256 },
        valueSchema: { type: "string" },
        required: false,
        readOnly: false,
      },
    ],
    values: {
      postName: "",
      postType: 1,
      postDesc: "",
    },
    errors: [],
    save: {
      method: "POST" as const,
      path: "/panel/governance/policies/save",
      bodySchema: { type: "object" },
    },
  };
}

function mockDataClassSummaries(policy: MockPolicy) {
  return Object.entries(policy.dataPermissions)
    .filter(([, entry]) => Object.values(entry.fieldPermissions).some((value) => value !== 0) || entry.rowPermission.trim().length > 0)
    .map(([className, entry]) => ({
      className,
      visibleFieldCount: Object.values(entry.fieldPermissions).filter((value) => value === 1 || value === 2).length,
    }));
}

function makeEditFormDescription(
  policy: MockPolicy,
  managementOperationCatalog: ManagementOperationCatalog,
  objectCatalog: PolicyObjectCatalog = [],
  entryTree?: PolicyEntryTree,
) {
  const baseFields: Record<string, unknown>[] = [
    {
      path: "/postName",
      label: "策略名称",
      control: { kind: "text", multiline: false, maxLength: 64 },
      valueSchema: { type: "string" },
      required: true,
      readOnly: false,
    },
    {
      path: "/postType",
      label: "策略类型",
      control: {
        kind: "select",
        multiple: false,
        presentation: "radio",
        options: [
          { value: 1, label: "接口策略", description: null, disabled: false, disabledReason: null },
          { value: 2, label: "对象策略", description: null, disabled: false, disabledReason: null },
        ],
      },
      valueSchema: { type: "number" },
      required: true,
      readOnly: true,
      readOnlyReason: "策略创建后不可修改类型",
    },
    {
      path: "/postDesc",
      label: "描述",
      control: { kind: "text", multiline: true, rows: 3, maxLength: 256 },
      valueSchema: { type: "string" },
      required: false,
      readOnly: false,
    },
  ];

  if (policy.postType === 1) {
    const validated = policyConfigurationValuesSchema.parse({
      managementOperations: [...policy.managementOperations],
      managementOperationCatalog: structuredClone(managementOperationCatalog),
    });
    return {
      fields: [
        ...baseFields,
        {
          path: "/managementOperations",
          label: "接口操作权限",
          control: {
            kind: "select",
            multiple: true,
            presentation: "checklist",
            options: managementOperationCatalog.groups.flatMap((group) =>
              group.operations.map((op) => ({
                value: op.id,
                label: op.label,
                description: op.endpoints.join(", "),
                groupPath: [group.label],
                disabled: false,
                disabledReason: null,
              })),
            ),
          },
          valueSchema: { type: "array", items: { type: "string" } },
          required: false,
          readOnly: false,
        },
      ],
      values: {
        postName: policy.postName,
        postType: policy.postType,
        postDesc: policy.postDesc,
        managementOperations: validated.managementOperations,
        managementOperationCatalog: validated.managementOperationCatalog,
        usageRoleCount: policy.roleCount,
        usageUserCount: policy.roleCount * 2,
        usageRoles: Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` })),
      },
      errors: [],
      save: {
        method: "POST" as const,
        path: "/panel/governance/policies/save",
        bodySchema: { type: "object" },
      },
    };
  }

  if (policy.postType === 3) {
    const resolvedEntryTree: PolicyEntryTree = entryTree ?? { canManage: true, manageRefusal: null, applications: [] };
    const validated = policyConfigurationValuesSchema.parse({
      objectCatalog: structuredClone(objectCatalog),
      entryTree: structuredClone(resolvedEntryTree),
    });
    const tierOptions = [
      { value: "none", label: "无权限", description: null, disabled: false, disabledReason: null },
      { value: "use", label: "使用", description: null, disabled: false, disabledReason: null },
      { value: "edit", label: "编辑", description: null, disabled: false, disabledReason: null },
    ];
    const matrixField = (path: string, label: string, rows: unknown[] = []) => ({
      path, label,
      control: { kind: "choice-matrix", presentation: "table", options: tierOptions, rows },
      valueSchema: { type: "object" }, required: false, readOnly: false,
    });
    const actionOptions = objectCatalog
      .filter((item) => item.kind === "ACTION")
      .map((item) => ({ value: item.id, label: item.label, description: null, disabled: false, disabledReason: null }));
    const actionItemField = (path: string, label: string, control: Record<string, unknown>, required = true) => ({
      path, label, control, valueSchema: { type: "string" }, required, readOnly: false,
    });
    const entryOptions = resolvedEntryTree.applications.flatMap((app) =>
      app.entries.map((entry) => ({
        value: entry.id,
        label: entry.label,
        description: entry.id,
        groupPath: [app.label],
        disabled: false,
        disabledReason: null,
      })),
    );
    const usageRoles = Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` }));
    return {
      fields: [
        ...baseFields,
        {
          path: "/entryIds", label: "应用入口",
          control: { kind: "select", multiple: true, presentation: "checklist", options: entryOptions },
          valueSchema: { type: "array", items: { type: "string" } }, required: false, readOnly: false,
        },
        matrixField("/panelGrants", "面板"),
        matrixField("/projectionGrants", "投影"),
        matrixField("/agentGrants", "智能体"),
        {
          path: "/actionGrants", label: "Action",
          control: {
            kind: "object-array", presentation: "table", defaultItem: { actionId: "", scopeKind: "all", className: "", field: "" },
            itemFields: [
              actionItemField("/actionId", "Action", { kind: "select", multiple: false, options: actionOptions }),
              actionItemField("/scopeKind", "范围", {
                kind: "select",
                multiple: false,
                options: [
                  { value: "all", label: "全部数据", description: null, disabled: false, disabledReason: null },
                  { value: "initiated_by_self", label: "本人发起", description: null, disabled: false, disabledReason: null },
                ],
              }),
              actionItemField("/className", "类", { kind: "text", multiline: false }, false),
              actionItemField("/field", "字段", { kind: "text", multiline: false }, false),
            ],
          },
          valueSchema: { type: "array" }, required: false, readOnly: false,
        },
        matrixField("/actionEditGrants", "Action 编辑"),
        matrixField("/workflowGrants", "工作流"),
      ],
      values: {
        postName: policy.postName, postType: policy.postType, postDesc: policy.postDesc,
        entryIds: [...(policy.entryIds ?? [])],
        panelGrants: { ...(policy.panelGrants ?? {}) },
        projectionGrants: { ...(policy.projectionGrants ?? {}) },
        agentGrants: { ...(policy.agentGrants ?? {}) },
        actionGrants: structuredClone(policy.actionGrants ?? []),
        actionEditGrants: { ...(policy.actionEditGrants ?? {}) },
        workflowGrants: { ...(policy.workflowGrants ?? {}) },
        objectCatalog: validated.objectCatalog,
        entryTree: validated.entryTree,
        usageRoleCount: policy.roleCount, usageUserCount: policy.roleCount * 2, usageRoles,
      },
      errors: [],
      save: { method: "POST" as const, path: "/panel/governance/policies/save", bodySchema: { type: "object" } },
    };
  }

  if (policy.fullData === true) {
    return {
      fields: [
        ...baseFields,
        {
          path: "/dataPermissions",
          label: "数据权限规则",
          control: { kind: "hidden" as const },
          valueSchema: { type: "object" },
          required: true,
          readOnly: true,
          readOnlyReason: "本策略已放开全部数据，无需按类配置规则。",
        },
      ],
      values: {
        postName: policy.postName,
        postType: policy.postType,
        postDesc: policy.postDesc,
        fullData: true,
        dataPermissions: {},
        dataClassSummaries: [],
        usageRoleCount: policy.roleCount,
        usageUserCount: policy.roleCount * 2,
        usageRoles: Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` })),
      },
      errors: [],
      save: {
        method: "POST" as const,
        path: "/panel/governance/policies/save",
        bodySchema: { type: "object" },
      },
    };
  }

  return {
    fields: [
      ...baseFields,
      {
        path: "/dataPermissions",
        label: "数据权限规则",
        control: {
          kind: "object",
          fields: [
            {
              path: "/SalesOrder",
              label: "销售订单",
              help: "SalesOrder",
              control: {
                kind: "object",
                fields: [
                  {
                    path: "/fieldPermissions",
                    label: "字段列权限",
                    control: {
                      kind: "choice-matrix",
                      options: [
                        { value: 0, label: "无权限", description: null, disabled: false, disabledReason: null },
                        { value: 1, label: "可见", description: null, disabled: false, disabledReason: null },
                        { value: 2, label: "仅分组", description: null, disabled: false, disabledReason: null },
                      ],
                      rows: [
                        {
                          key: "id",
                          label: "订单主键",
                          description: "id",
                          badge: "string",
                          disabled: true,
                          disabledReason: "主键字段始终保留既有权限，不可修改",
                        },
                        {
                          key: "orderNo",
                          label: "订单号",
                          description: "orderNo",
                          badge: "string",
                          disabled: false,
                          disabledReason: null,
                        },
                        {
                          key: "amount",
                          label: "金额",
                          description: "amount",
                          badge: "number",
                          disabled: false,
                          disabledReason: null,
                        },
                        {
                          key: "amount.sum",
                          label: "总金额",
                          description: "amount.sum",
                          badge: "指标",
                          disabled: false,
                          disabledReason: null,
                        },
                      ],
                    },
                    valueSchema: { type: "object" },
                    required: true,
                    readOnly: false,
                  },
                  {
                    path: "/rowPermission",
                    label: "行级过滤条件",
                    control: {
                      kind: "text",
                      multiline: true,
                      rows: 4,
                      variables: [
                        {
                          label: "对象属性",
                          items: [{ label: "大区", value: "region", badge: "string" }],
                        },
                        {
                          label: "账号与组织属性",
                          items: [{ label: "所属大区", value: "${org.region}", badge: "org" }],
                        },
                      ],
                    },
                    valueSchema: { type: "string" },
                    required: false,
                    readOnly: false,
                  },
                ],
              },
              valueSchema: { type: "object" },
              required: true,
              readOnly: false,
            },
            {
              path: "/CustomerProfile",
              label: "客户档案",
              help: "CustomerProfile",
              control: {
                kind: "object",
                fields: [
                  {
                    path: "/fieldPermissions",
                    label: "字段列权限",
                    control: {
                      kind: "choice-matrix",
                      options: [
                        { value: 0, label: "无权限", description: null, disabled: false, disabledReason: null },
                        { value: 1, label: "可见", description: null, disabled: false, disabledReason: null },
                        { value: 2, label: "仅分组", description: null, disabled: false, disabledReason: null },
                      ],
                      rows: [
                        {
                          key: "customerId",
                          label: "客户主键",
                          description: "customerId",
                          badge: "string",
                          disabled: true,
                          disabledReason: "主键字段始终保留既有权限，不可修改",
                        },
                        {
                          key: "customerName",
                          label: "客户名称",
                          description: "customerName",
                          badge: "string",
                          disabled: false,
                          disabledReason: null,
                        },
                        {
                          key: "phone",
                          label: "手机号",
                          description: "phone",
                          badge: "string",
                          disabled: false,
                          disabledReason: null,
                        },
                      ],
                    },
                    valueSchema: { type: "object" },
                    required: true,
                    readOnly: false,
                  },
                  {
                    path: "/rowPermission",
                    label: "行级过滤条件",
                    control: {
                      kind: "text",
                      multiline: true,
                      rows: 4,
                      variables: [
                        {
                          label: "对象属性",
                          items: [{ label: "客户名称", value: "customerName", badge: "string" }],
                        },
                      ],
                    },
                    valueSchema: { type: "string" },
                    required: false,
                    readOnly: false,
                  },
                ],
              },
              valueSchema: { type: "object" },
              required: true,
              readOnly: false,
            },
          ],
        },
        valueSchema: { type: "object" },
        required: true,
        readOnly: false,
      },
    ],
    values: {
      postName: policy.postName,
      postType: policy.postType,
      postDesc: policy.postDesc,
      ...(policy.postType === 2 ? { fullData: false } : {}),
      ...(policy.entryIds ? { entryIds: [...policy.entryIds] } : {}),
      dataPermissions: Object.fromEntries(
        Object.entries(policy.dataPermissions)
          .filter(
            ([, entry]) =>
              entry.rowPermission.trim().length > 0
              || Object.values(entry.fieldPermissions).some((value) => value !== 0),
          )
          .map(([className, entry]) => [className, structuredClone(entry)]),
      ),
      dataClassSummaries: mockDataClassSummaries(policy),
      usageRoleCount: policy.roleCount,
      usageUserCount: policy.roleCount * 2,
      usageRoles: Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` })),
    },
    errors: [],
    save: {
      method: "POST" as const,
      path: "/panel/governance/policies/save",
      bodySchema: { type: "object" },
    },
  };
}

/** Owner operations that read or write the page itself instead of one target record. */
const PAGE_LEVEL_OPERATIONS = new Set<string>();

function buildExpandedPanel(panelSource: { manifest: { state: Record<string, unknown>; members: Record<string, unknown> } }) {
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
            : PAGE_LEVEL_OPERATIONS.has(op)
              ? { source: "none" as const }
              : { source: "input" as const, input: "target", objectType: id },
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

async function mountCatalogPanel(options?: {
  initialPolicies?: MockPolicy[];
  confirmLeaveUnsaved?: () => Promise<boolean>;
  createUnavailableReason?: string;
}) {
  const { manifest, projections } = buildExpandedPanel(policiesPanelSource as never);
  const policies = options?.initialPolicies ? structuredClone(options.initialPolicies) : makeInitialPolicies();
  const queryCalls: Array<{ search?: string; page?: { number: number; size: number } }> = [];
  const dispatchedCalls: Array<{ operationId: string; invocation: Record<string, unknown> }> = [];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();
  const confirmLeaveMock = options?.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);

  const { element, template } = codedPanelTarget(policiesPanelHtml);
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
      pageKey: "permissions-policies",
      url: () => "/permissions/policies",
      label: () => "权限策略",
      initial: { detailPath: "/permissions/policies/detail" },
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
    use: { applicationId: "permissions", useId: "permissions-policies" },
    messages: policiesPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (preparation: { intentId: string; operationId: string }) => {
      const last = dispatchedCalls.at(-1);
      const call = (
        last?.invocation as {
          call?: { target?: { kind?: string; primaryKey?: string }; input?: { values?: Record<string, unknown> } };
        }
      )?.call;

      if (preparation.operationId.endsWith(".save")) {
        const values = call?.input?.values ?? {};
        const createdId = `policy-new-${policies.length + 1}`;
        policies.unshift({
          id: createdId,
          postName: String(values.postName ?? "").trim(),
          postType: Number(values.postType) === 2 ? 2 : 1,
          postDesc: String(values.postDesc ?? ""),
          roleCount: 0,
          childCount: 0,
          managementOperations: [],
          dataPermissions: {},
        });
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: {
              kind: "success" as const,
              message: "创建成功",
              created: { objectType: PERMISSION_POLICY, primaryKey: createdId },
              data: { id: createdId } as Record<string, string>,
            },
          },
        };
      }

      if (preparation.operationId.endsWith(".deletePolicy")) {
        const targetId = call?.target?.primaryKey ?? "";
        const idx = policies.findIndex((p) => p.id === targetId);
        if (idx >= 0) policies.splice(idx, 1);
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: { kind: "success" as const, message: "策略已删除", data: {} as Record<string, string> },
          },
        };
      }

      throw new Error(`Unexpected operation ${preparation.operationId}`);
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/read" && init?.method === "POST") {
          return Response.json({ kind: "json", value: { total: 0, policies: [] } });
        }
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
        if (slot === "policiesList") {
          return {
            status: "ready",
            value: {
              deletePolicy: {
                handlerRef: DELETE_PERMISSION_POLICY,
                label: "删除权限策略",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "row" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: `${DELETE_PERMISSION_POLICY}.inspect-impact` },
              },
            } as never,
          };
        }
        if (slot === "createPolicyForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${PERMISSION_POLICY}.save`,
                label: "保存权限策略",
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

      if (slot === "policiesList") {
        const inputs = (request.inputs ?? {}) as { search?: string };
        const runtime = (request.runtimeParams ?? {}) as { search?: string; page?: { number: number; size: number } };
        const search = runtime.search ?? inputs.search ?? "";
        const page = runtime.page;
        queryCalls.push({ ...(search ? { search } : {}), ...(page ? { page } : {}) });
        const keyword = search.trim().toLowerCase();
        const filtered = keyword
          ? policies.filter(
              (p) => p.postName.toLowerCase().includes(keyword) || p.postDesc.toLowerCase().includes(keyword),
            )
          : policies;
        const pageNum = page?.number ?? 1;
        const pageSize = page?.size ?? 20;
        const slice = filtered.slice((pageNum - 1) * pageSize, pageNum * pageSize);
        const rowOperations: Record<string, Record<string, { available: boolean; unavailable?: { reason: string } }>> = {};
        for (const row of slice) {
          const rowKey = panelRowOperationKey({ className: PERMISSION_POLICY, primaryKey: row.id });
          rowOperations[rowKey] = {
            deletePolicy: row.deleteUnavailableReason
              ? { available: false, unavailable: { reason: row.deleteUnavailableReason } }
              : { available: true },
          };
        }
        return {
          status: "ready",
          value: {
            rows: slice.map(toPolicyRecord),
            total: filtered.length,
          } as never,
          rowOperations: rowOperations as never,
        };
      }

      if (slot === "createPolicyForm") {
        const desc = panelFormDescriptionSchema.parse(makeCreateFormDescription());
        return { status: "ready", value: desc as never };
      }

      return { status: "empty" };
    },
  });

  await runPanelModule(policiesPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();
  cleanups.push(() => {
    mounted?.dispose();
  });
  await Vue.nextTick();

  return {
    element,
    mounted: mounted!,
    policies,
    queryCalls,
    dispatchedCalls,
    navigateMock,
    notifyMock,
    confirmLeaveMock,
  };
}

async function mountDetailPanel(options: {
  policy: MockPolicy;
  managementOperationCatalog?: ManagementOperationCatalog;
  objectCatalog?: PolicyObjectCatalog;
  entryTree?: PolicyEntryTree;
  saveOutcome?: (values: Record<string, unknown>) => {
    kind: "refusal";
    code: string;
    message: string;
    errors?: Array<{
      field: string;
      code: "required" | "invalid_option" | "invalid_number" | "invalid_time" | "invalid_array" | "invalid_object" | "value_too_long" | "target_unavailable" | "invalid_format" | "already_exists";
      message: string;
    }>;
  } | null;
  confirmLeaveUnsaved?: () => Promise<boolean>;
  saveUnavailableReason?: string;
  objectGrantReadOnlyFields?: string[];
}) {
  const { manifest, projections } = buildExpandedPanel(policyDetailPanelSource as never);
  const policy = structuredClone(options.policy);
  const managementOperationCatalog: ManagementOperationCatalog = structuredClone(
    options.managementOperationCatalog ?? {
      groups: [
        {
          id: "authorization",
          label: "权限与策略管理",
          operations: [
            {
              id: "authorization.policies.read",
              label: "查看权限策略",
              access: "READ",
              accessLabel: "查看",
              endpoints: ["GET /api/governance/policies", "GET /api/governance/policies/{id}"],
            },
            {
              id: "authorization.policies.change",
              label: "更改权限策略",
              access: "CHANGE",
              accessLabel: "更改",
              endpoints: ["POST /api/governance/policies/save"],
            },
          ],
        },
        {
          id: "records",
          label: "审计日志",
          operations: [
            {
              id: "records.audit.read",
              label: "查看审计日志",
              access: "READ",
              accessLabel: "查看",
              endpoints: ["GET /api/audit/logs"],
            },
          ],
        },
        {
          id: "member-api-keys",
          label: "成员 API Key 签发与吊销",
          description: "可以替成员签发、吊销 API Key；拿到 Key 就能以该成员的身份调用接口，请只授给确需的人或服务账号。",
          operations: [
            {
              id: "members.api-keys.issue-batch",
              label: "批量签发 API 密钥",
              access: "CHANGE",
              accessLabel: "更改",
              endpoints: ["POST /api/users/api-keys/batch"],
            },
            {
              id: "members.api-keys.revoke",
              label: "吊销成员的全部 API 密钥",
              access: "CHANGE",
              accessLabel: "更改",
              endpoints: ["POST /api/users/api-keys/revoke"],
            },
          ],
        },
      ],
    },
  );

  const formReadCalls: Array<{ draft: Record<string, unknown> | null }> = [];
  const readOpCalls: Array<{ operationId: string; target: unknown; input: Record<string, unknown> }> = [];
  const dispatchedCalls: Array<{ operationId: string; invocation: Record<string, unknown> }> = [];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const navigateBackMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();
  const confirmLeaveMock = options.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);

  const { element, template } = codedPanelTarget(policyDetailPanelHtml);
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
      pageKey: "permissions-policy-detail",
      url: () => `/permissions/policies/detail?selected=${encodeURIComponent(policy.id)}`,
      label: () => policy.postName,
      initial: {
        selected: { className: PERMISSION_POLICY, primaryKey: policy.id },
        catalogPath: "/permissions/policies",
        membersPath: "/permissions/members",
        roleDetailPath: "/permissions/roles/detail",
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
      confirmLeaveUnsaved: confirmLeaveMock,
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-policy-detail" },
    messages: policyDetailPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (
      preparation: { intentId: string; operationId: string },
      hooks?: { onDispatched?: (response: never) => void },
    ) => {
      const last = dispatchedCalls.at(-1);
      const call = (
        last?.invocation as {
          call?: { target?: { kind?: string; primaryKey?: string } | null; input?: { values?: Record<string, unknown> } };
        }
      )?.call;

      if (preparation.operationId.endsWith(".save")) {
        const values = call?.input?.values ?? {};
        const customOutcome = options.saveOutcome?.(values) ?? null;
        if (customOutcome) {
          return {
            decision: "confirm" as const,
            response: {
              kind: "dispatched" as const,
              intentId: preparation.intentId,
              outcome: customOutcome,
            },
          };
        }
        if (typeof values.postName === "string") policy.postName = values.postName;
        if (typeof values.postDesc === "string") policy.postDesc = values.postDesc;
        if (Array.isArray(values.managementOperations)) {
          policy.managementOperations = structuredClone(values.managementOperations as string[]);
        }
        if (Array.isArray(values.entryIds)) {
          policy.entryIds = structuredClone(values.entryIds as string[]);
        }
        if (values.panelGrants && typeof values.panelGrants === "object") {
          policy.panelGrants = structuredClone(values.panelGrants as Record<string, string>);
        }
        if (values.projectionGrants && typeof values.projectionGrants === "object") {
          policy.projectionGrants = structuredClone(values.projectionGrants as Record<string, string>);
        }
        if (values.agentGrants && typeof values.agentGrants === "object") {
          policy.agentGrants = structuredClone(values.agentGrants as Record<string, string>);
        }
        if (Array.isArray(values.actionGrants)) {
          policy.actionGrants = structuredClone(values.actionGrants as MockPolicy["actionGrants"]);
        }
        if (values.actionEditGrants && typeof values.actionEditGrants === "object") {
          policy.actionEditGrants = structuredClone(values.actionEditGrants as Record<string, string>);
        }
        if (values.dataPermissions && typeof values.dataPermissions === "object") {
          policy.dataPermissions = structuredClone(values.dataPermissions as MockPolicy["dataPermissions"]);
        }
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: { kind: "success" as const, message: "保存成功", data: { id: policy.id } as Record<string, string | boolean> },
          },
        };
      }

      if (preparation.operationId.endsWith(".delete")) {
        // As the platform host does: what the owner reports removed reaches the page before the receipt returns.
        const removed = { objectType: PERMISSION_POLICY, primaryKey: policy.id };
        const affected = { objects: [removed], objectTypes: [PERMISSION_POLICY], removed: [removed] };
        const response = {
          kind: "dispatched" as const,
          intentId: preparation.intentId,
          outcome: { kind: "success" as const, message: "权限策略已删除", data: {} as Record<string, string | boolean>, affected },
        };
        hooks?.onDispatched?.(response as never);
        mounted?.refresh(null, affected);
        return { decision: "confirm" as const, response };
      }

      throw new Error(`Unexpected operation ${preparation.operationId}`);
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
        if (path === "/panel-operations/read" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as {
            operationId: string;
            call?: { target?: unknown; input?: Record<string, unknown> };
          };
          const input = payload.call?.input ?? {};
          readOpCalls.push({ operationId: payload.operationId, target: payload.call?.target, input });
          return new Response(
            JSON.stringify({ kind: "json", value: {} }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      },
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if ("operations" in request && request.operations === true) {
        if (slot === "policyForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${PERMISSION_POLICY}.save`,
                label: "保存权限策略",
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
        if (slot === "deletePolicy") {
          return {
            status: "ready",
            value: {
              delete: {
                handlerRef: DELETE_PERMISSION_POLICY,
                label: "删除权限策略",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(policy.deleteUnavailableReason
                  ? { unavailable: { reason: policy.deleteUnavailableReason } }
                  : {}),
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "header" || slot === "defaultPolicyBanner") {
        return { status: "ready", value: toPolicyRecord(policy) as never };
      }
      if (slot === "inspectSubjectPicker") {
        return {
          status: "ready",
          value: {
            options: [
              { value: "user-alice", label: "Alice (alice)", primaryKey: "user-alice" },
            ],
          } as never,
        };
      }
      if (slot === "dataClassPicker" && "dataName" in request && request.dataName === "options") {
        const all = [
          { primaryKey: "SalesOrder", value: "SalesOrder", label: "销售订单", description: "SalesOrder" },
          { primaryKey: "CustomerProfile", value: "CustomerProfile", label: "客户档案", description: "CustomerProfile" },
        ];
        const options = all.filter((option) => {
          const entry = policy.dataPermissions[option.value];
          return !entry || (!entry.rowPermission && Object.values(entry.fieldPermissions).every((tier) => tier === 0));
        });
        return {
          status: "ready",
          value: { options, total: options.length } as never,
        };
      }
      if (slot === "policyForm") {
        const runtime = (request.runtimeParams ?? {}) as { draft?: Record<string, unknown> };
        const inputs = (request.inputs ?? {}) as { draft?: Record<string, unknown> };
        const draft = runtime.draft ?? inputs.draft ?? null;
        formReadCalls.push({ draft: draft ? structuredClone(draft) : null });
        const desc = makeEditFormDescription(policy, managementOperationCatalog, options.objectCatalog ?? [], options.entryTree);
        if (draft) {
          desc.values = { ...desc.values, ...draft } as typeof desc.values;
        }
        for (const field of desc.fields) {
          if (typeof field.path === "string" && options.objectGrantReadOnlyFields?.includes(field.path)) field.readOnly = true;
        }
        return { status: "ready", value: panelFormDescriptionSchema.parse(desc) as never };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(policyDetailPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();
  cleanups.push(() => {
    mounted?.dispose();
  });
  await Vue.nextTick();

  return {
    element,
    mounted: mounted!,
    policy,
    formReadCalls,
    readOpCalls,
    dispatchedCalls,
    navigateMock,
    navigateBackMock,
    notifyMock,
    confirmLeaveMock,
  };
}

describe("governance-policies catalog panel component", () => {
  it("omits legacy pending button and dialog on catalog page", async () => {
    const { element } = await mountCatalogPanel();

    await vi.waitFor(
      () => {
        expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
      },
      { timeout: 15_000 },
    );

    expect(element.querySelector('[data-action="open-pending-grants"]')).toBeNull();
    expect(document.body.querySelector('[data-dialog="pending-grants"]')).toBeNull();
  }, 20_000);

  it("renders 20 rows/page, navigates to detail on row click, and enforces row-level delete availability in overflow menu", async () => {
    const { element, queryCalls, navigateMock, dispatchedCalls } = await mountCatalogPanel();

    await vi.waitFor(
      () => {
        expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
      },
      { timeout: 15_000 },
    );
    expect(queryCalls[0]?.page).toEqual({ number: 1, size: 20 });

    const rows = [...element.querySelectorAll<HTMLTableRowElement>("tbody tr")];
    expect(rows[0]!.textContent).toContain("平台运营基础策略");
    expect(rows[0]!.textContent).toContain("API 和菜单权限");
    expect(rows[0]!.textContent).toContain("1 项接口操作");
    expect(rows[1]!.textContent).toContain("华东销售数据策略");
    expect(rows[1]!.textContent).toContain("数据权限");

    // No inline Edit or Delete buttons on rows; Delete is tucked inside the `···` overflow menu.
    expect(
      [...rows[0]!.querySelectorAll<HTMLButtonElement>("button")].some(
        (b) => b.textContent?.trim() === "编辑" || b.textContent?.trim() === "删除",
      ),
    ).toBe(false);
    expect(rows[0]!.querySelector(".sdk-object-list-action-more-btn")).not.toBeNull();

    // Clicking a row navigates to /permissions/policies/detail?selected=<id>
    rows[1]!.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=policy-data-sales");

    // Row 0 has childCount=2 -> opening `···` shows disabled deletePolicy with owner reason in hover/focus tooltip
    rows[0]!.querySelector<HTMLButtonElement>(".sdk-object-list-action-more-btn")!.click();
    await flushPromises();
    const deleteItems = [...document.body.querySelectorAll<HTMLElement>('[data-operation="deletePolicy"]')];
    const parentDelete = deleteItems[0]!;
    expect(parentDelete.getAttribute("aria-disabled")).toBe("true");
    const parentDeleteTrigger = parentDelete.querySelector<HTMLElement>(".sdk-unavailable-trigger");
    expect(parentDeleteTrigger?.getAttribute("aria-label")).toBe("删除: 该权限策略下存在子策略，请先移除子策略");

    // Row 2 (policy-api-leaf) has no children -> opening `···` and clicking delete dispatches permissionPolicies.delete
    rows[2]!.querySelector<HTMLButtonElement>(".sdk-object-list-action-more-btn")!.click();
    await flushPromises();
    const leafDelete = [...document.body.querySelectorAll<HTMLElement>('[data-operation="deletePolicy"]')][2]!;
    expect(leafDelete.getAttribute("aria-disabled")).not.toBe("true");
    leafDelete.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls).toHaveLength(1);
    });
    expect(dispatchedCalls[0]).toMatchObject({
      operationId: "policiesList.deletePolicy",
      invocation: {
        call: {
          target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: "policy-api-leaf" },
          input: {},
        },
      },
    });
  }, 20_000);

  it("guards create dialog close on unsaved edits and navigates to newly created policy detail after save", async () => {
    const confirmLeaveUnsaved = vi.fn<[], Promise<boolean>>().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { element, mounted, navigateMock, dispatchedCalls } = await mountCatalogPanel({
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
    }, { timeout: 15_000 });

    // Open create dialog via PageHeader primary button
    const createBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find((b) =>
      b.textContent?.includes("创建权限策略"),
    )!;
    createBtn.click();
    await vi.waitFor(() => {
      expect(mounted.instance.state.values.value.creating).toBe(true);
      expect(document.body.querySelector(".el-dialog")).not.toBeNull();
    });

    const visibleDialog = () =>
      [...document.body.querySelectorAll<HTMLElement>(".el-overlay")]
        .find((overlay) => overlay.style.display !== "none")
        ?.querySelector<HTMLElement>(".el-dialog") ?? null;

    await vi.waitFor(
      () => {
        expect(visibleDialog()?.querySelector<HTMLInputElement>("input.el-input__inner, input")).not.toBeNull();
      },
      { timeout: 5000 },
    );

    // Dirty the create form
    const nameInput = visibleDialog()!.querySelector<HTMLInputElement>("input.el-input__inner, input")!;
    nameInput.value = "新测试策略";
    nameInput.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    // First close attempt via X button -> user rejects leaving -> dialog remains open
    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(1);
    expect(mounted.instance.state.values.value.creating).toBe(true);

    // Submit create form -> closes dialog and navigates directly to detail page of newly created policy
    const submitBtn = [...visibleDialog()!.querySelectorAll<HTMLButtonElement>("button")].find(
      (b) => b.textContent?.trim() === "创建",
    )!;
    expect(submitBtn.disabled).toBe(false);
    submitBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "createPolicyForm.save")).toBe(true);
      expect(mounted.instance.state.values.value.creating).toBe(false);
      expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=policy-new-26");
    });
  }, 20_000);
});

describe("governance-policy-detail panel component", () => {
  it("renders postType=1 group-rooted per-operation tree with indeterminate group checkboxes, endpoints, zero coupling, and single-transaction save", async () => {
    const initial = makeInitialPolicies()[0]!;
    const { element, mounted, dispatchedCalls } = await mountDetailPanel({ policy: initial });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-section="management-operations"]')).not.toBeNull();
    });
    expect(element.querySelector('[data-section="basic"]')).toBeNull();
    expect(element.textContent).toContain("被 3 个角色使用 · 影响 6 人");
    expect(element.querySelector('[data-section="data"]')).toBeNull();

    // Group roots render with leading expand arrow and group checkbox; partial selection shows indeterminate.
    const authGroupRow = element.querySelector('[data-op-group-row="authorization"]')!;
    expect(authGroupRow).not.toBeNull();
    expect(element.querySelector('[data-op-group-desc="member-api-keys"]')?.textContent?.trim()).toBe(
      "可以替成员签发、吊销 API Key；拿到 Key 就能以该成员的身份调用接口，请只授给确需的人或服务账号。",
    );
    expect(element.querySelector('[data-op-group-desc="authorization"]')).toBeNull();
    expect(element.querySelector('[data-op-group-check="authorization"] .is-indeterminate')).not.toBeNull();

    // Expanding authorization group reveals per-operation checkboxes, access tags, and all endpoint paths.
    expect(element.querySelector('[data-op-group-ops="authorization"]')).toBeNull();
    element.querySelector<HTMLButtonElement>('[data-op-group-expand="authorization"]')!.click();
    await Vue.nextTick();
    const opsBox = element.querySelector('[data-op-group-ops="authorization"]')!;
    expect(opsBox).not.toBeNull();
    expect(opsBox.querySelector('[data-op-row="authorization.policies.read"] [data-op-access="READ"]')?.textContent?.trim()).toBe("查看");
    expect(opsBox.querySelector('[data-op-endpoints="authorization.policies.read"]')?.textContent).toContain("GET /api/governance/policies");
    expect(opsBox.querySelector('[data-op-endpoints="authorization.policies.read"]')?.textContent).toContain("GET /api/governance/policies/{id}");
    expect(opsBox.querySelector('[data-op-row="authorization.policies.change"] [data-op-access="CHANGE"]')?.textContent?.trim()).toBe("更改");
    expect(opsBox.querySelector('[data-op-endpoints="authorization.policies.change"]')?.textContent).toContain("POST /api/governance/policies/save");

    // Zero coupling: checking CHANGE does NOT check READ; unchecking READ does NOT uncheck CHANGE.
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    element.querySelector<HTMLInputElement>('[data-op-check="authorization.policies.change"] input')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementOperations).toEqual([
      "authorization.policies.read",
      "authorization.policies.change",
    ]);
    element.querySelector<HTMLInputElement>('[data-op-check="authorization.policies.read"] input')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementOperations).toEqual(["authorization.policies.change"]);

    // Group checkbox toggles all operations in the group.
    element.querySelector<HTMLInputElement>('[data-op-group-check="member-api-keys"] input')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementOperations).toEqual([
      "authorization.policies.change",
      "members.api-keys.issue-batch",
      "members.api-keys.revoke",
    ]);

    // "全部只读" selects every READ operation across all groups.
    element.querySelector<HTMLButtonElement>('[data-action="management-all-readonly"]')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementOperations).toEqual([
      "authorization.policies.read",
      "records.audit.read",
    ]);

    // "清空" clears all operations.
    element.querySelector<HTMLButtonElement>('[data-action="management-clear"]')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementOperations).toEqual([]);

    // Select specific operations, rename policy, and save in one transaction.
    formHandle.set("/postName", "平台运营基础策略-已修改");
    element.querySelector<HTMLInputElement>('[data-op-check="authorization.policies.change"] input')!.click();
    element.querySelector<HTMLInputElement>('[data-op-group-check="records"] input')!.click();
    await flushPromises();
    await Vue.nextTick();

    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
      b.textContent?.includes("Save") || b.textContent?.includes("保存"),
    )!;
    saveBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyForm.save")).toBe(true);
    });
    const saveCall = dispatchedCalls.find((c) => c.operationId === "policyForm.save")!;
    expect(saveCall.invocation).toMatchObject({
      call: {
        target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: "policy-api-parent" },
        input: {
          values: {
            postName: "平台运营基础策略-已修改",
            managementOperations: ["authorization.policies.change", "records.audit.read"],
          },
        },
      },
    });
  });

  it("renders postType=2 as a granted-class table, edits rows and fields in the drawer, adds classes through the picker, and saves one draft", async () => {
    const initial = makeInitialPolicies()[1]!;
    const confirmLeaveUnsaved = vi.fn<[], Promise<boolean>>().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { element, mounted, dispatchedCalls, navigateMock } = await mountDetailPanel({
      policy: initial,
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-section="data"]')).not.toBeNull();
    });
    expect(element.querySelector('[data-section="management-operations"]')).toBeNull();

    // Only classes already granted appear in the table: SalesOrder is configured, CustomerProfile is not.
    expect(element.textContent).toContain("销售订单");
    expect(element.textContent).toContain("region = '${org.region}'");
    expect(element.querySelector('[data-section="data"]')?.textContent).not.toContain("客户档案");
    expect(element.querySelector('[data-class-name]')).toBeNull();
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).toContain("3");
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).not.toContain("有未保存的修改");

    // Edit opens the right drawer with both the column matrix and row-condition editor in the same form draft.
    const editBtn = [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) =>
      button.textContent?.trim() === "编辑",
    )!;
    editBtn.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector(".el-drawer")).not.toBeNull();
      expect(document.body.querySelector(".el-drawer")?.textContent).toContain("订单号");
      expect(document.body.querySelector(".el-drawer")?.textContent).toContain("行级过滤条件");
    });

    const formHandle = mounted.instance.forms.handle("policyForm")!;
    formHandle.set("/dataPermissions/SalesOrder/rowPermission", "region = 'east'");
    await flushPromises();
    await Vue.nextTick();
    expect(formHandle.dirty.value).toBe(true);
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).toContain("有未保存的修改");
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).not.toContain("3");

    // Add class uses a picker of not-yet-granted classes, then opens the same drawer for the first selected class.
    const addBtn = [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) =>
      button.textContent?.includes("添加类"),
    )!;
    addBtn.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector(".el-dialog")?.textContent).toContain("客户档案");
    });
    const pickerRow = document.body.querySelector<HTMLElement>('[data-picker-option="CustomerProfile"]')!;
    expect(pickerRow.textContent).toContain("客户档案");
    pickerRow.click();
    await flushPromises();
    await Vue.nextTick();
    document.body.querySelector<HTMLButtonElement>("[data-picker-confirm]")!.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector(".el-drawer")?.textContent).toContain("客户档案");
    });

    // The table and drawer do not save by themselves; the header save submits the shared form draft once.
    formHandle.set("/dataPermissions/CustomerProfile/rowPermission", "customerName != ''");
    await flushPromises();
    await Vue.nextTick();
    const customerRow = [...element.querySelectorAll<HTMLElement>('[data-section="data"] .policy-data-row')].find((row) =>
      row.textContent?.includes("客户档案"),
    );
    expect(customerRow?.textContent).toContain("有未保存的修改");
    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
      b.textContent?.includes("Save") || b.textContent?.includes("保存"),
    )!;
    saveBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyForm.save")).toBe(true);
    });
    const saveCall = dispatchedCalls.find((c) => c.operationId === "policyForm.save")!;
    expect(saveCall.invocation).toMatchObject({
      call: {
        target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: "policy-data-sales" },
        input: {
          values: {
            dataPermissions: {
              SalesOrder: {
                rowPermission: "region = 'east'",
              },
              CustomerProfile: {
                rowPermission: "customerName != ''",
              },
            },
          },
        },
      },
    });
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it("writes every selected data class into the draft and opens the first drawer", async () => {
    const initial = structuredClone(makeInitialPolicies()[1]!);
    initial.dataPermissions = {
      SalesOrder: { fieldPermissions: { id: 0, orderNo: 0, amount: 0, "amount.sum": 0 }, rowPermission: "" },
      CustomerProfile: { fieldPermissions: { customerId: 0, customerName: 0, phone: 0 }, rowPermission: "" },
    };
    const { element, mounted } = await mountDetailPanel({ policy: initial });
    await vi.waitFor(() => expect(element.querySelector('[data-section="data"]')).not.toBeNull());
    [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) => button.textContent?.includes("添加类"))!.click();
    await vi.waitFor(() => expect(document.body.querySelector('[data-picker-option="SalesOrder"]')).not.toBeNull());
    expect(mounted.instance.state.values.value.addingDataClasses).toBe(true);
    document.body.querySelector<HTMLElement>('[data-picker-option="SalesOrder"]')!.click();
    document.body.querySelector<HTMLElement>('[data-picker-option="CustomerProfile"]')!.click();
    await flushPromises();
    document.body.querySelector<HTMLButtonElement>("[data-picker-confirm]")!.click();
    await vi.waitFor(() => expect(document.body.querySelector(".el-drawer")?.textContent).toContain("销售订单"));
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    expect(formHandle.dirty.value).toBe(true);
    const rows = element.querySelectorAll('[data-section="data"] .policy-data-row');
    expect([...rows].some((row) => row.textContent?.includes("销售订单"))).toBe(true);
    expect([...rows].some((row) => row.textContent?.includes("客户档案"))).toBe(true);
    expect(mounted.instance.state.values.value.pickedDataClasses).toEqual([]);
  });

  it("marks unconfigured added data classes, surfaces server refusal, allows inline removal, and syncs primary key visibility", async () => {
    const initial = structuredClone(makeInitialPolicies()[1]!);
    initial.dataPermissions = {};
    const { element, mounted, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      saveOutcome: (values) => {
        const data = (values.dataPermissions ?? {}) as Record<string, { fieldPermissions?: Record<string, number>; rowPermission?: string }>;
        const empty = Object.entries(data)
          .filter(([, entry]) => {
            const hasField = Object.values(entry.fieldPermissions ?? {}).some((v) => v !== 0);
            return !hasField && !(entry.rowPermission ?? "").trim();
          })
          .map(([name]) => (name === "CustomerProfile" ? "客户档案" : name));
        if (empty.length > 0) {
          const message = `以下类还没有配置任何字段权限：${empty.join("、")}。请先配置，或把它们移除。`;
          return {
            kind: "refusal",
            code: "POLICY_INVALID_INPUT",
            message,
            errors: [{ field: "/dataPermissions", code: "required", message }],
          };
        }
        return null;
      },
    });
    await vi.waitFor(() => expect(element.querySelector('[data-section="data"]')).not.toBeNull());

    // Add both SalesOrder and CustomerProfile
    [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) => button.textContent?.includes("添加类"))!.click();
    await vi.waitFor(() => expect(document.body.querySelector('[data-picker-option="SalesOrder"]')).not.toBeNull());
    document.body.querySelector<HTMLElement>('[data-picker-option="SalesOrder"]')!.click();
    document.body.querySelector<HTMLElement>('[data-picker-option="CustomerProfile"]')!.click();
    await flushPromises();
    document.body.querySelector<HTMLButtonElement>("[data-picker-confirm]")!.click();
    await vi.waitFor(() => expect(document.body.querySelector(".el-drawer")?.textContent).toContain("销售订单"));

    // Both rows show unconfigured badge and inline Remove button
    const rowOf = (label: string) =>
      [...element.querySelectorAll<HTMLElement>('[data-section="data"] .policy-data-row')].find((row) =>
        row.textContent?.includes(label),
      );
    expect(rowOf("销售订单")?.querySelector("[data-unconfigured-class]")?.textContent?.trim()).toBe("待配置权限");
    expect(rowOf("客户档案")?.querySelector("[data-unconfigured-class]")?.textContent?.trim()).toBe("待配置权限");
    expect(rowOf("客户档案")?.querySelector('[data-remove-class="CustomerProfile"]')).not.toBeNull();

    // Configure one editable field on SalesOrder -> primary key id automatically syncs to visible (1)
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    formHandle.set("/dataPermissions/SalesOrder/fieldPermissions", { id: 0, orderNo: 1, amount: 0, "amount.sum": 0 });
    await flushPromises();
    await Vue.nextTick();
    const salesMatrix = (formHandle.values.value.dataPermissions as Record<string, { fieldPermissions: Record<string, number> }>).SalesOrder.fieldPermissions;
    expect(salesMatrix.id).toBe(1);

    // Save with CustomerProfile still unconfigured -> server refusal message displayed in data section
    const saveBtn = () =>
      [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
        b.textContent?.includes("Save") || b.textContent?.includes("保存"),
      )!;
    saveBtn().click();
    await vi.waitFor(() => {
      expect(element.querySelector("[data-data-permissions-error]")?.textContent).toContain("客户档案");
    });

    // Remove CustomerProfile inline -> disappears from table, error clears, and saving succeeds with only SalesOrder
    element.querySelector<HTMLButtonElement>('[data-remove-class="CustomerProfile"]')!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(rowOf("客户档案")).toBeUndefined();
    expect(element.querySelector("[data-data-permissions-error]")).toBeNull();

    saveBtn().click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.filter((c) => c.operationId === "policyForm.save")).toHaveLength(2);
    });
    const secondSave = dispatchedCalls.filter((c) => c.operationId === "policyForm.save")[1]!;
    const savedData = ((secondSave.invocation as { call?: { input?: { values?: { dataPermissions?: Record<string, unknown> } } } }).call?.input?.values?.dataPermissions ?? {});
    expect(Object.keys(savedData)).toEqual(["SalesOrder"]);
  });

  it("discards unsaved draft and navigates back to catalog immediately after deleting active policy", async () => {
    const initial = makeInitialPolicies()[1]!;
    const confirmLeaveUnsaved = vi.fn<[], Promise<boolean>>().mockResolvedValue(false);
    const { element, mounted, dispatchedCalls, navigateMock } = await mountDetailPanel({
      policy: initial,
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-section="data"]')).not.toBeNull();
    });

    // Make form dirty before deleting
    mounted.instance.forms.handle("policyForm")!.set("/postName", "待删除的脏草稿");
    await flushPromises();
    await Vue.nextTick();

    // Open `···` overflow menu in page header to reach Edit basic info and Delete policy
    const moreBtn = element.querySelector<HTMLButtonElement>('[data-action="more-actions"]')!;
    expect(moreBtn).not.toBeNull();
    moreBtn.click();
    await flushPromises();

    let deleteBtn: HTMLButtonElement | undefined;
    await vi.waitFor(() => {
      deleteBtn = [...document.body.querySelectorAll<HTMLButtonElement>(".policy-detail-more-menu button")].find((b) =>
        b.textContent?.includes("删除权限策略"),
      );
      expect(deleteBtn).toBeDefined();
    });
    deleteBtn!.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "deletePolicy.delete")).toBe(true);
      expect(navigateMock).toHaveBeenCalledWith("/permissions/policies");
    });
    // Deletion discarded the form cleanly without triggering confirmLeaveUnsaved
    expect(confirmLeaveUnsaved).not.toHaveBeenCalled();
  });

  it("renders entry file tree and full object catalog writing the same draft, handles gaps, builtin Use-only, collapsed kinds, IME search, and single save", async () => {
    const twoTierLevels = [
      { id: "none", label: "无权限" },
      { id: "use", label: "使用" },
      { id: "edit", label: "编辑" },
    ];
    const builtinLevels = [
      { id: "none", label: "无权限" },
      { id: "use", label: "使用" },
    ];
    const extraProjections: PolicyObjectCatalog = Array.from({ length: 60 }, (_, index) => ({
      layer: "PRODUCT",
      kind: "PROJECTION",
      kindLabel: "投影",
      id: `proj-${index + 1}`,
      label: index === 0 ? "教职工列表投影" : `内置投影 ${index + 1}`,
      builtin: true,
      field: "/projectionGrants",
      levels: builtinLevels,
    }));
    const objectCatalog: PolicyObjectCatalog = [
      {
        layer: "PRODUCT",
        kind: "PANEL",
        kindLabel: "面板",
        id: "p-order",
        label: "订单面板",
        builtin: false,
        field: "/panelGrants",
        levels: twoTierLevels,
      },
      {
        layer: "PRODUCT",
        kind: "PANEL",
        kindLabel: "面板",
        id: "builtin-header",
        label: "内置页头",
        builtin: true,
        field: "/panelGrants",
        levels: builtinLevels,
      },
      ...extraProjections,
      {
        layer: "CAPABILITY",
        kind: "ACTION",
        kindLabel: "动作",
        id: "act-close",
        label: "关闭订单",
        builtin: false,
        field: "/actionGrants",
        editField: "/actionEditGrants",
        levels: [{ id: "execute", label: "执行" }, { id: "edit", label: "编辑" }],
      },
    ];
    const entryTree: PolicyEntryTree = {
      canManage: true,
      manageRefusal: null,
      applications: [
        {
          id: "sales",
          label: "销售应用",
          entries: [
            {
              id: "sales/orders",
              label: "订单工作台",
              granted: true,
              objects: [
                {
                  layer: "PRODUCT",
                  kind: "PANEL",
                  kindLabel: "面板",
                  id: "p-order",
                  label: "订单面板",
                  builtin: false,
                  field: "/panelGrants",
                  levels: twoTierLevels,
                  requiredVerb: "USE",
                  grantedTier: null,
                  gap: true,
                  grantable: true,
                },
                {
                  layer: "PRODUCT",
                  kind: "PANEL",
                  kindLabel: "面板",
                  id: "builtin-header",
                  label: "内置页头",
                  builtin: true,
                  field: "/panelGrants",
                  levels: builtinLevels,
                  requiredVerb: "USE",
                  grantedTier: null,
                  gap: true,
                  grantable: true,
                },
                {
                  layer: "CAPABILITY",
                  kind: "ACTION",
                  kindLabel: "动作",
                  id: "act-close",
                  label: "关闭订单",
                  builtin: false,
                  field: "/actionGrants",
                  editField: "/actionEditGrants",
                  levels: [{ id: "execute", label: "执行" }, { id: "edit", label: "编辑" }],
                  requiredVerb: "EXECUTE",
                  grantedTier: null,
                  gap: true,
                  grantable: true,
                  targetClass: "SalesOrder",
                  targetKeyField: "id",
                },
              ],
            },
            {
              id: "sales/customers",
              label: "客户档案",
              granted: false,
              objects: [
                {
                  layer: "PRODUCT",
                  kind: "PROJECTION",
                  kindLabel: "投影",
                  id: "proj-1",
                  label: "教职工列表投影",
                  builtin: true,
                  field: "/projectionGrants",
                  levels: builtinLevels,
                  requiredVerb: "USE",
                  grantedTier: null,
                  gap: false,
                  grantable: true,
                },
              ],
            },
          ],
        },
        {
          id: "sales-2",
          label: "销售应用",
          entries: [
            { id: "sales-2/leads", label: "线索池", granted: false, objects: [] },
          ],
        },
      ],
    };

    const initial: MockPolicy = {
      ...makeInitialPolicies()[1]!,
      postType: 3,
      entryIds: ["sales/orders"],
      panelGrants: {},
      projectionGrants: {},
      actionGrants: [],
      actionEditGrants: {},
    };
    const { element, mounted, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      objectCatalog,
      entryTree,
    });

    await vi.waitFor(() => {
      expect(element.querySelector("[data-entry-tree]")).not.toBeNull();
    });

    // Two apps stay separate; sales is partially selected (indeterminate).
    expect([...element.querySelectorAll("[data-entry-app-group]")].map((el) => el.getAttribute("data-entry-app-group")))
      .toEqual(["sales", "sales-2"]);
    expect(element.querySelector('[data-entry-app-check="sales"] .is-indeterminate')).not.toBeNull();

    // Two tabs: Entries and Objects; no createKinds or objectPicker anywhere.
    const tabs = [...element.querySelectorAll<HTMLButtonElement>("[data-grant-tab]")];
    expect(tabs.map((el) => el.getAttribute("data-grant-tab"))).toEqual(["entry", "object"]);
    expect(element.querySelector('[data-action="open-grant-picker"]')).toBeNull();
    expect(element.querySelector('[data-section="create-kinds"]')).toBeNull();

    // Expand sales/orders to see its 3 object rows with inline gaps and inline Fill buttons.
    expect(element.querySelector('[data-entry-objects="sales/orders"]')).toBeNull();
    element.querySelector<HTMLButtonElement>('[data-entry-expand="sales/orders"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:PANEL:p-order"]')).not.toBeNull();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:PANEL:builtin-header"]')).not.toBeNull();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:ACTION:act-close"]')).not.toBeNull();

    // Built-in object offers only "无权限" and "使用" (no "编辑").
    const builtinRow = element.querySelector('[data-entry-object="sales/orders:PANEL:builtin-header"]')!;
    expect([...builtinRow.querySelectorAll<HTMLButtonElement>(".policy-seg-btn")].map((b) => b.textContent?.trim()))
      .toEqual(["无权限", "使用"]);

    // Clicking inline Fill on builtin-header grants "use" in the shared draft and clears its gap immediately.
    element.querySelector<HTMLButtonElement>('[data-entry-object-fill="sales/orders:PANEL:builtin-header"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:PANEL:builtin-header"]')).toBeNull();
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    expect(formHandle.values.value.panelGrants).toEqual({ "builtin-header": "use" });

    // Edit p-order directly to "edit" in Entry tab, and toggle action execute + edit.
    element.querySelector<HTMLButtonElement>('[data-tier-btn="PANEL:p-order:edit"]')!.click();
    element.querySelector<HTMLInputElement>('[data-action-execute="act-close"] input')!.click();
    element.querySelector<HTMLInputElement>('[data-action-edit="act-close"] input')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:PANEL:p-order"]')).toBeNull();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:ACTION:act-close"]')).toBeNull();

    // Checking sales/customers brings its built-in projection dependency into the same draft.
    element.querySelector<HTMLInputElement>('[data-entry-check="sales/customers"] input')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.projectionGrants).toEqual({ "proj-1": "use" });

    // Unchecking sales/customers revokes exclusive proj-1 and Undo restores both.
    element.querySelector<HTMLInputElement>('[data-entry-check="sales/customers"] input')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-section="entry-revoke-summary"]')).not.toBeNull();
    expect(formHandle.values.value.projectionGrants).toEqual({});
    element.querySelector<HTMLButtonElement>('[data-action="undo-entry-revoke"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-section="entry-revoke-summary"]')).toBeNull();
    expect(formHandle.values.value.projectionGrants).toEqual({ "proj-1": "use" });

    // Switch to Object tab: grouped by Product layer / Capability layer -> Kind, collapsed by default.
    element.querySelector<HTMLButtonElement>('[data-grant-tab="object"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-object-layer="PRODUCT"]')).not.toBeNull();
    expect(element.querySelector('[data-object-layer="CAPABILITY"]')).not.toBeNull();
    // 60 projections stay unmounted until PROJECTION kind is expanded.
    expect(element.querySelector('[data-object-kind-rows="PROJECTION"]')).toBeNull();
    expect(element.querySelectorAll('[data-object-row^="PROJECTION:"]')).toHaveLength(0);

    // Expanding PANEL shows edits made in Entry tab immediately ("p-order" = edit, "builtin-header" = use).
    element.querySelector<HTMLButtonElement>('[data-object-kind-expand="PANEL"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-tier-btn="PANEL:p-order:edit"]')?.classList.contains("is-active")).toBe(true);
    expect(element.querySelector('[data-tier-btn="PANEL:builtin-header:use"]')?.classList.contains("is-active")).toBe(true);

    // Changing p-order to "none" in Object tab immediately reflects as a gap back in Entry tab.
    element.querySelector<HTMLButtonElement>('[data-tier-btn="PANEL:p-order:none"]')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.panelGrants).toEqual({ "builtin-header": "use" });

    // IME composition does not filter until compositionend.
    const searchInput = element.querySelector<HTMLInputElement>("input[data-grant-search], [data-grant-search] input")!;
    searchInput.dispatchEvent(new Event("compositionstart"));
    searchInput.value = "jiao";
    searchInput.dispatchEvent(new Event("input"));
    await Vue.nextTick();
    // Still collapsed because composition is active.
    expect(element.querySelector('[data-object-kind-rows="PROJECTION"]')).toBeNull();
    searchInput.value = "教职工";
    searchInput.dispatchEvent(new Event("compositionend"));
    await Vue.nextTick();
    expect(element.querySelectorAll('[data-object-row^="PROJECTION:"]')).toHaveLength(1);
    searchInput.value = "";
    searchInput.dispatchEvent(new Event("input"));
    await Vue.nextTick();

    // "只看已给的" filters out ungranted objects (e.g. only 1 of 60 projections remains).
    element.querySelector<HTMLInputElement>("[data-object-only-granted] input")!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-object-kind-group="PROJECTION"]')?.textContent).toContain("1 / 1");

    // Back to Entry tab: p-order is now marked as a gap because we set it to none in Object tab.
    element.querySelector<HTMLButtonElement>('[data-grant-tab="entry"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector('[data-entry-object-gap="sales/orders:PANEL:p-order"]')).not.toBeNull();

    // Single Save submits entries and object grant fields together in one transaction.
    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
      b.textContent?.includes("Save") || b.textContent?.includes("保存"),
    )!;
    saveBtn.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyForm.save")).toBe(true);
    });
    const saveCall = dispatchedCalls.find((c) => c.operationId === "policyForm.save")!;
    expect(saveCall.invocation).toMatchObject({
      call: {
        target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: initial.id },
        input: {
          values: {
            entryIds: ["sales/orders", "sales/customers"],
            panelGrants: { "builtin-header": "use" },
            projectionGrants: { "proj-1": "use" },
            actionGrants: [{ actionId: "act-close", scopeKind: "all", className: "", field: "" }],
            actionEditGrants: { "act-close": "edit" },
          },
        },
      },
    });
  });

  it("bulk-sets and clears object grants per kind within the current filtered results", async () => {
    const fullLevels = [
      { id: "none", label: "无权限" },
      { id: "use", label: "使用" },
      { id: "edit", label: "编辑" },
    ];
    const useOnlyLevels = [
      { id: "none", label: "无权限" },
      { id: "use", label: "使用" },
    ];
    const objectCatalog: PolicyObjectCatalog = [
      {
        layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "p-alpha", label: "普通面板 Alpha",
        builtin: false, field: "/panelGrants", levels: fullLevels,
      },
      {
        layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "p-beta", label: "普通面板 Beta",
        builtin: false, field: "/panelGrants", levels: fullLevels,
      },
      {
        layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "p-builtin", label: "内置面板",
        builtin: true, field: "/panelGrants", levels: useOnlyLevels,
      },
      {
        layer: "PRODUCT", kind: "PROJECTION", kindLabel: "投影", id: "proj-builtin", label: "内置投影",
        builtin: true, field: "/projectionGrants", levels: useOnlyLevels,
      },
      {
        layer: "CAPABILITY", kind: "ACTION", kindLabel: "动作", id: "act-one", label: "关闭订单",
        builtin: false, field: "/actionGrants", editField: "/actionEditGrants", levels: [],
      },
      {
        layer: "CAPABILITY", kind: "ACTION", kindLabel: "动作", id: "act-two", label: "重开订单",
        builtin: false, field: "/actionGrants", editField: "/actionEditGrants", levels: [],
      },
    ];
    const initial: MockPolicy = {
      ...makeInitialPolicies()[1]!,
      postType: 3,
      entryIds: [],
      panelGrants: { "p-alpha": "edit" },
      projectionGrants: {},
      actionGrants: [{ actionId: "act-one", scopeKind: "initiated_by_self", className: "SalesOrder", field: "id" }],
      actionEditGrants: { "act-one": "edit" },
    };
    const { element, mounted, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      objectCatalog,
    });
    const formHandle = () => mounted.instance.forms.handle("policyForm")!;

    function visibleKindDropdownItems(kind: string): HTMLElement[] {
      return [...document.querySelectorAll<HTMLElement>(".el-dropdown__popper")]
        .filter((popper) => popper.getAttribute("aria-hidden") !== "true" && popper.style.display !== "none")
        .flatMap((popper) => [...popper.querySelectorAll<HTMLElement>(`[data-object-kind-set-tier^="${kind}:"]`)]);
    }

    async function openKindBulkMenu(kind: string) {
      element.querySelector<HTMLButtonElement>(`[data-object-kind-set-all="${kind}"]`)!.click();
      await vi.waitFor(() => {
        expect(visibleKindDropdownItems(kind).length).toBeGreaterThan(0);
      });
    }

    async function chooseKindTier(kind: string, tier: string) {
      await openKindBulkMenu(kind);
      const item = visibleKindDropdownItems(kind).find((el) =>
        el.getAttribute("data-object-kind-set-tier") === `${kind}:${tier}`,
      );
      expect(item, `${kind}:${tier} dropdown item`).toBeDefined();
      item!.click();
      await flushPromises();
      await Vue.nextTick();
    }

    await vi.waitFor(() => {
      expect(element.querySelector('[data-grant-tab="object"]')).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>('[data-grant-tab="object"]')!.click();
    await Vue.nextTick();

    element.querySelector<HTMLButtonElement>('[data-object-kind-expand="PANEL"]')!.click();
    await Vue.nextTick();
    expect(element.querySelector<HTMLButtonElement>('[data-object-kind-set-all="PANEL"]')).not.toBeNull();
    expect(element.querySelector<HTMLButtonElement>('[data-object-kind-clear="PANEL"]')).not.toBeNull();
    await openKindBulkMenu("PANEL");
    expect(visibleKindDropdownItems("PANEL").map((item) => item.getAttribute("data-object-kind-set-tier")))
      .toEqual(expect.arrayContaining(["PANEL:use", "PANEL:edit"]));
    document.body.click();
    await Vue.nextTick();

    await chooseKindTier("PANEL", "edit");
    expect(formHandle().values.value.panelGrants).toEqual({ "p-alpha": "edit", "p-beta": "edit" });
    await chooseKindTier("PANEL", "use");
    expect(formHandle().values.value.panelGrants).toEqual({
      "p-alpha": "use",
      "p-beta": "use",
      "p-builtin": "use",
    });

    element.querySelector<HTMLButtonElement>('[data-object-kind-expand="PROJECTION"]')!.click();
    await Vue.nextTick();
    await openKindBulkMenu("PROJECTION");
    expect(visibleKindDropdownItems("PROJECTION").some((item) =>
      item.getAttribute("data-object-kind-set-tier") === "PROJECTION:use",
    )).toBe(true);
    expect(visibleKindDropdownItems("PROJECTION").some((item) =>
      item.getAttribute("data-object-kind-set-tier") === "PROJECTION:edit",
    )).toBe(false);
    await chooseKindTier("PROJECTION", "use");
    expect(formHandle().values.value.projectionGrants).toEqual({ "proj-builtin": "use" });

    const searchInput = element.querySelector<HTMLInputElement>("input[data-grant-search], [data-grant-search] input")!;
    searchInput.value = "alpha";
    searchInput.dispatchEvent(new Event("input"));
    await Vue.nextTick();
    expect(element.querySelectorAll('[data-object-row^="PANEL:"]')).toHaveLength(1);
    element.querySelector<HTMLButtonElement>('[data-object-kind-clear="PANEL"]')!.click();
    await Vue.nextTick();
    expect(formHandle().values.value.panelGrants).toEqual({
      "p-beta": "use",
      "p-builtin": "use",
    });

    searchInput.value = "beta";
    searchInput.dispatchEvent(new Event("input"));
    await Vue.nextTick();
    element.querySelector<HTMLButtonElement>('[data-object-kind-clear="PANEL"]')!.click();
    await Vue.nextTick();
    expect(formHandle().values.value.panelGrants).toEqual({ "p-builtin": "use" });

    searchInput.value = "";
    searchInput.dispatchEvent(new Event("input"));
    await Vue.nextTick();
    element.querySelector<HTMLInputElement>("[data-object-only-granted] input")!.click();
    await Vue.nextTick();
    expect(element.querySelectorAll('[data-object-row^="PANEL:"]')).toHaveLength(1);
    await chooseKindTier("PANEL", "use");
    expect(formHandle().values.value.panelGrants).toEqual({ "p-builtin": "use" });
    element.querySelector<HTMLButtonElement>('[data-object-kind-clear="PANEL"]')!.click();
    await Vue.nextTick();
    expect(formHandle().values.value.panelGrants).toEqual({});
    element.querySelector<HTMLInputElement>("[data-object-only-granted] input")!.click();
    await Vue.nextTick();

    element.querySelector<HTMLButtonElement>('[data-object-kind-expand="ACTION"]')!.click();
    await Vue.nextTick();
    await openKindBulkMenu("ACTION");
    expect(visibleKindDropdownItems("ACTION").map((item) => item.getAttribute("data-object-kind-set-tier")))
      .toEqual(expect.arrayContaining(["ACTION:execute", "ACTION:edit"]));
    await chooseKindTier("ACTION", "execute");
    expect(formHandle().values.value.actionGrants).toEqual([
      { actionId: "act-one", scopeKind: "initiated_by_self", className: "SalesOrder", field: "id" },
      { actionId: "act-two", scopeKind: "all", className: "", field: "" },
    ]);
    await chooseKindTier("ACTION", "edit");
    expect(formHandle().values.value.actionEditGrants).toEqual({ "act-one": "edit", "act-two": "edit" });

    element.querySelector<HTMLButtonElement>('[data-object-kind-clear="ACTION"]')!.click();
    await Vue.nextTick();
    expect(formHandle().values.value.actionGrants).toEqual([]);
    expect(formHandle().values.value.actionEditGrants).toEqual({});

    await chooseKindTier("PANEL", "use");
    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((button) =>
      button.textContent?.includes("Save") || button.textContent?.includes("保存"),
    )!;
    saveBtn.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((call) => call.operationId === "policyForm.save")).toBe(true);
    });
    const saveCall = dispatchedCalls.find((call) => call.operationId === "policyForm.save")!;
    const input = (saveCall.invocation as {
      call: { input: { values: Record<string, unknown>; submittedFields?: string[] } };
    }).call.input;
    expect(input.values.panelGrants).toEqual({ "p-alpha": "use", "p-beta": "use", "p-builtin": "use" });
    expect(input.values.projectionGrants).toEqual({ "proj-builtin": "use" });
    expect(input.values.actionGrants).toEqual([]);
    expect(input.values.actionEditGrants).toEqual({});
    expect(input.submittedFields).toEqual(expect.arrayContaining([
      "/panelGrants",
      "/projectionGrants",
      "/actionGrants",
      "/actionEditGrants",
    ]));
  }, 20_000);

  it("offers only the tiers a restricted policy allows for each object kind", async () => {
    const useOnlyLevels = [
      { id: "none", label: "无权限" },
      { id: "use", label: "使用" },
    ];
    const objectCatalog: PolicyObjectCatalog = [
      {
        layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "p-alpha", label: "普通面板 Alpha",
        builtin: false, field: "/panelGrants", levels: useOnlyLevels,
      },
      {
        layer: "CAPABILITY", kind: "ACTION", kindLabel: "动作", id: "act-one", label: "关闭订单",
        builtin: false, field: "/actionGrants", editField: "/actionEditGrants", levels: [],
      },
    ];
    const initial: MockPolicy = { ...makeInitialPolicies()[1]!, postType: 3, entryIds: [] };
    const { element } = await mountDetailPanel({
      policy: initial,
      objectCatalog,
      objectGrantReadOnlyFields: ["/actionEditGrants"],
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-grant-tab="object"]')).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>('[data-grant-tab="object"]')!.click();
    await Vue.nextTick();
    function visibleKindItems(kind: string): HTMLElement[] {
      return [...document.querySelectorAll<HTMLElement>(".el-dropdown__popper")]
        .filter((popper) => popper.getAttribute("aria-hidden") !== "true" && popper.style.display !== "none")
        .flatMap((popper) => [...popper.querySelectorAll<HTMLElement>(`[data-object-kind-set-tier^="${kind}:"]`)]);
    }
    element.querySelector<HTMLButtonElement>('[data-object-kind-set-all="PANEL"]')!.click();
    await vi.waitFor(() => {
      expect(visibleKindItems("PANEL").some((item) =>
        item.getAttribute("data-object-kind-set-tier") === "PANEL:use",
      )).toBe(true);
    });
    expect(visibleKindItems("PANEL").some((item) =>
      item.getAttribute("data-object-kind-set-tier") === "PANEL:edit",
    )).toBe(false);
    element.querySelector<HTMLButtonElement>('[data-object-kind-set-all="ACTION"]')!.click();
    await vi.waitFor(() => {
      expect(visibleKindItems("ACTION").some((item) =>
        item.getAttribute("data-object-kind-set-tier") === "ACTION:execute",
      )).toBe(true);
    });
    expect(visibleKindItems("ACTION").some((item) =>
      item.getAttribute("data-object-kind-set-tier") === "ACTION:edit",
    )).toBe(false);
  });

  it("disables object bulk controls with the owner save-unavailable reason", async () => {
    const reason = "需要「权限策略管理」的更改权限。";
    const objectCatalog: PolicyObjectCatalog = [
      {
        layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "p-alpha", label: "普通面板 Alpha",
        builtin: false, field: "/panelGrants",
        levels: [
          { id: "none", label: "无权限" },
          { id: "use", label: "使用" },
        ],
      },
    ];
    const initial: MockPolicy = {
      ...makeInitialPolicies()[1]!,
      postType: 3,
      entryIds: [],
      panelGrants: { "p-alpha": "use" },
    };
    const { element } = await mountDetailPanel({
      policy: initial,
      objectCatalog,
      saveUnavailableReason: reason,
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-grant-tab="object"]')).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>('[data-grant-tab="object"]')!.click();
    await Vue.nextTick();

    const setAll = element.querySelector<HTMLButtonElement>('[data-object-kind-set-all="PANEL"]')!;
    const clear = element.querySelector<HTMLButtonElement>('[data-object-kind-clear="PANEL"]')!;
    expect(setAll.disabled).toBe(true);
    expect(setAll.title).toBe(reason);
    expect(clear.disabled).toBe(true);
    expect(clear.title).toBe(reason);
  });

  it("links checking access to the member page instead of carrying the card itself", async () => {
    const initial: MockPolicy = { ...makeInitialPolicies()[1]!, postType: 3, entryIds: ["sales/orders"] };
    const { element, readOpCalls } = await mountDetailPanel({
      policy: initial,
      entryTree: {
        canManage: true,
        manageRefusal: null,
        applications: [{ id: "sales", label: "销售应用", entries: [{ id: "sales/orders", label: "订单工作台", granted: true, objects: [] }] }],
      },
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-action="inspect-access-link"]')).not.toBeNull();
    });
    const link = element.querySelector<HTMLAnchorElement>('[data-action="inspect-access-link"]')!;
    expect(link.getAttribute("href")).toBe(`#/permissions/members?inspectPolicy=${initial.id}`);
    expect(readOpCalls.every((c) => c.operationId !== "policyAccess.inspectAccess")).toBe(true);
    expect(element.querySelector('[data-section="inspect-access"]')).toBeNull();
  });

  it("delegates header back to host navigateBack with catalogPath", async () => {
    const initial = makeInitialPolicies()[1]!;
    const { element, navigateMock, navigateBackMock } = await mountDetailPanel({ policy: initial });

    await vi.waitFor(() => {
      expect(element.querySelector<HTMLButtonElement>(".sdk-page-header-back")).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>(".sdk-page-header-back")!.click();

    expect(navigateBackMock).toHaveBeenCalledWith("/permissions/policies", navigateMock);
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it("disables policy create and policy detail edit controls with Java's localized reason when save is unavailable", async () => {
    const reason = "需要「权限策略管理」的更改权限。";
    const catalog = await mountCatalogPanel({ createUnavailableReason: reason });
    await vi.waitFor(() => {
      const createBtn = catalog.element.querySelector<HTMLButtonElement>('[data-test="create-policy-btn"]');
      expect(createBtn?.disabled).toBe(true);
      expect(createBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
    }, { timeout: 5000 });

    const detail = await mountDetailPanel({
      policy: makeInitialPolicies()[0]!,
      saveUnavailableReason: reason,
    });
    await vi.waitFor(() => {
      const readOnlyBtn = detail.element.querySelector<HTMLButtonElement>('[data-action="management-all-readonly"]');
      const clearBtn = detail.element.querySelector<HTMLButtonElement>('[data-action="management-clear"]');
      expect(readOnlyBtn?.disabled).toBe(true);
      expect(readOnlyBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
      expect(clearBtn?.disabled).toBe(true);
      expect(clearBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
    }, { timeout: 5000 });
    detail.element.querySelector<HTMLButtonElement>('[data-action="more-actions"]')!.click();
    await vi.waitFor(() => {
      const editBasicBtn = document.body.querySelector<HTMLButtonElement>('[data-action="edit-basic"]');
      expect(editBasicBtn?.disabled).toBe(true);
      expect(editBasicBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(reason);
    }, { timeout: 5000 });
  });

  it("renders missing action, metric, agent, and component dependencies as non-grantable gaps without broken controls", async () => {
    const initial: MockPolicy = { ...makeInitialPolicies()[1]!, postType: 3, entryIds: ["sales/orders"] };
    const unavailable = "对象不存在或不可用";
    const { element } = await mountDetailPanel({
      policy: initial,
      entryTree: {
        canManage: true,
        manageRefusal: null,
        applications: [{
          id: "sales",
          label: "销售应用",
          entries: [{
            id: "sales/orders",
            label: "订单工作台",
            granted: true,
            objects: [
              {
                layer: "CAPABILITY", kind: "ACTION", kindLabel: "动作", id: "act-deleted",
                label: "act-deleted", builtin: false, field: "", levels: [],
                requiredVerb: "EXECUTE", grantedTier: null, gap: true, grantable: false, restriction: unavailable,
              },
              {
                layer: "CAPABILITY", kind: "ACTION", kindLabel: "动作", id: "act-unpublished",
                label: "act-unpublished", builtin: false, field: "", levels: [],
                requiredVerb: "EXECUTE", grantedTier: null, gap: true, grantable: false, restriction: unavailable,
              },
              {
                layer: "CAPABILITY", kind: "METRIC", kindLabel: "指标", id: "metric-deleted",
                label: "metric-deleted", builtin: false, field: "", levels: [],
                requiredVerb: "USE", grantedTier: null, gap: true, grantable: false, restriction: unavailable,
              },
              {
                layer: "CAPABILITY", kind: "AGENT", kindLabel: "智能体", id: "agent-deleted",
                label: "agent-deleted", builtin: false, field: "", levels: [],
                requiredVerb: "USE", grantedTier: null, gap: true, grantable: false, restriction: unavailable,
              },
              {
                layer: "PRODUCT", kind: "COMPONENT", kindLabel: "组件", id: "@acme/pkg:RemovedCard",
                label: "@acme/pkg:RemovedCard", builtin: false, field: "", levels: [],
                requiredVerb: "USE", grantedTier: null, gap: true, grantable: false, restriction: unavailable,
              },
            ],
          }],
        }],
      },
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-entry-expand="sales/orders"]')).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>('[data-entry-expand="sales/orders"]')!.click();
    await Vue.nextTick();

    for (const [kind, id] of [
      ["ACTION", "act-deleted"],
      ["ACTION", "act-unpublished"],
      ["METRIC", "metric-deleted"],
      ["AGENT", "agent-deleted"],
      ["COMPONENT", "@acme/pkg:RemovedCard"],
    ]) {
      const row = element.querySelector<HTMLElement>(`[data-entry-object="sales/orders:${kind}:${id}"]`);
      expect(row, `expected row for ${kind}:${id}`).not.toBeNull();
      expect(row?.querySelector(`[data-entry-object-gap="sales/orders:${kind}:${id}"]`)).not.toBeNull();
      expect(row?.querySelector(`[data-entry-object-fill="sales/orders:${kind}:${id}"]`)).toBeNull();
      expect(row?.textContent).toContain(unavailable);
      expect(row?.textContent).not.toContain("none");
      expect(row?.querySelector(`[data-action-execute="${id}"]`)).toBeNull();
      expect(row?.querySelector(`[data-action-edit="${id}"]`)).toBeNull();
    }
  });

  it("displays full-data summary tag in the policy catalog and full-data notice without add-class in policy detail", async () => {
    const fullDataPolicy: MockPolicy = {
      id: "policy-full-data",
      postName: "All Data Permissions",
      postType: 2,
      postDesc: "Preset full data policy",
      roleCount: 1,
      childCount: 0,
      fullData: true,
      managementOperations: [],
      dataPermissions: {},
    };

    expect(() => panelFormDescriptionSchema.parse(makeEditFormDescription(fullDataPolicy, { groups: [] }))).not.toThrow();

    const catalog = await mountCatalogPanel({ initialPolicies: [fullDataPolicy] });
    await vi.waitFor(() => {
      expect(catalog.element.querySelector('[data-summary-kind="full-data"]')?.textContent?.trim()).toBe("全部数据");
    });
    expect(catalog.element.textContent).not.toContain("未配置");

    const detail = await mountDetailPanel({ policy: fullDataPolicy });
    await vi.waitFor(() => {
      expect(detail.element.querySelector("[data-full-data-notice]")).not.toBeNull();
    });
    expect(detail.element.querySelector("[data-full-data-badge]")?.textContent?.trim()).toBe("全部数据");
    expect(detail.element.querySelector("[data-full-data-notice]")?.textContent).toContain("本策略已放开全部数据");
    expect(detail.element.querySelector('[data-action="add-data-class"]')).toBeNull();
    expect(detail.element.textContent).not.toContain("还没有给任何类");
  });

  it("omits per-app wildcard switch for virtual object-detail group and keeps object-detail entries excluded from ENTRY:*", async () => {
    const objectPolicy: MockPolicy = {
      id: "policy-entry-wildcard-check",
      postName: "Entry Wildcard Scope Policy",
      postType: 3,
      postDesc: "Checks real app vs virtual object-detail group",
      roleCount: 1,
      childCount: 0,
      managementOperations: [],
      entryIds: ["*"],
      panelGrants: {},
      dataPermissions: {},
    };

    const { element } = await mountDetailPanel({
      policy: objectPolicy,
      entryTree: {
        canManage: true,
        manageRefusal: null,
        applications: [
          {
            id: "sales",
            label: "销售应用",
            entries: [{
              id: "sales/orders",
              label: "订单列表",
              granted: true,
              objects: [{
                layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "panel-orders",
                label: "订单面板", builtin: false, field: "/panelGrants",
                levels: [{ id: "none", label: "无" }, { id: "use", label: "使用" }],
                requiredVerb: "USE", grantedTier: null, gap: true, grantable: true,
              }],
            }],
          },
          {
            id: "object-detail",
            label: "业务类详情",
            entries: [{
              id: "object-detail:Order",
              label: "Order",
              granted: false,
              objects: [{
                layer: "PRODUCT", kind: "PANEL", kindLabel: "面板", id: "panel-order-detail",
                label: "订单详情面板", builtin: false, field: "/panelGrants",
                levels: [{ id: "none", label: "无" }, { id: "use", label: "使用" }],
                requiredVerb: "USE", grantedTier: null, gap: true, grantable: true,
              }],
            }],
          },
        ],
      },
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-entry-app-group="sales"]')).not.toBeNull();
      expect(element.querySelector('[data-entry-app-group="object-detail"]')).not.toBeNull();
    });

    // Real app renders per-app wildcard switch and is covered by ENTRY:* (with its real missing gap).
    expect(element.querySelector('[data-entry-app-wildcard="sales"]')).not.toBeNull();
    expect(element.querySelector('[data-entry-row="sales/orders"] [data-entry-wildcard-covered]')).not.toBeNull();
    expect(element.querySelector('[data-entry-gap="sales/orders"]')).not.toBeNull();

    // Virtual object-detail group omits per-app wildcard switch and is NOT covered by ENTRY:*.
    expect(element.querySelector('[data-entry-app-wildcard="object-detail"]')).toBeNull();
    expect(element.querySelector('[data-entry-row="object-detail:Order"] [data-entry-wildcard-covered]')).toBeNull();
    expect(element.querySelector('[data-entry-gap="object-detail:Order"]')).toBeNull();
  });
});
