import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { DELETE_PERMISSION_ATTRIBUTE, PERMISSION_ATTRIBUTE, platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/workbench-ui/i18n";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "../../../../../../packages/platform-shell/src/panel-host";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "../../../../../../packages/platform-web/src/panel-module";
import panelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-user-attributes/panel.json";
import panelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-user-attributes/panel.html?raw";
import panelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-user-attributes/panel.mjs?raw";

/* 权限管理「用户属性」面板（builtin-product-governance-user-attributes）组件级交互回归测试。 */

const STAMP = "2026-12-10T00:00:00.000Z";
const DEFINER_REASON = "只有域管理员或持有全数据的成员能定义派生用户属性";

const ROWS = [
  { attrName: "工号", className: "员工 (Employee)", matchField: "企业微信 (wecom)", accountField: "登录名（loginCode）", match: "区分大小写", valueField: "工号 (empNo)" },
  { attrName: "部门", className: "员工 (Employee)", matchField: "企业微信 (wecom)", accountField: "用户 ID（id）", match: "忽略大小写", valueField: "部门 (dept)" },
];

function buildExpandedPanel() {
  const typeEntries = Object.fromEntries(Object.entries(platformObjectTypes).map(([id, def]) => [id, {
    id,
    label: id,
    reads: def.reads ?? {},
    operations: (def.operations ?? []).map(op => ({
      id: op,
      label: op,
      kind: op.endsWith(".save") ? ("form.save" as const) : ("action" as const),
      effect: "write" as const,
      batch: false,
      target: op.endsWith(".save") ? { source: "draft" as const, objectType: id } : { source: "input" as const, input: "attribute", objectType: id },
      input: [],
    })),
  }]));
  const { state, members, ...decl } = panelSource.manifest as unknown as {
    state: Record<string, unknown>; members: Record<string, { id: string; name?: string; description?: string }>;
  };
  const projections = new Map<string, unknown>();
  const placements: Record<string, unknown> = {};
  for (const [member, def] of Object.entries(members)) {
    const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
      state: state as never, components: sdkComponents as never, typeTable: { objectTypes: typeEntries } as never,
    });
    projections.set(def.id, { status: "ready", projection: {
      ...projection, id: def.id, visibility: "platform", domainId: null, ownerId: null, editable: false, revision: 1,
      createdAt: STAMP, updatedAt: STAMP, name: def.name ?? member, description: def.description ?? member,
    } });
    placements[member] = { ...placement, target: { projectionId: def.id } };
  }
  return { manifest: { ...decl, state, members: placements }, projections };
}

function formDescription(name: string | null, readOnlyReason?: string) {
  const field = (path: string, label: string, control: Record<string, unknown>) => ({
    path, label, control, valueSchema: { type: "string" }, required: true,
    readOnly: Boolean(readOnlyReason) || (path === "/attrName" && name !== null),
    ...(readOnlyReason ? { readOnlyReason } : {}),
  });
  const select = (values: string[]) => ({ kind: "select", options: values.map(value => ({ value, label: value, description: null, disabled: false, disabledReason: null })) });
  return {
    fields: [
      field("/attrName", "属性名", { kind: "text", maxLength: 100 }),
      field("/className", "来源类", select(["Employee"])),
      field("/matchField", "匹配字段", select(["wecom", "empNo"])),
      field("/accountField", "账号字段", select(["id", "loginCode"])),
      field("/match", "匹配方式", select(["exact", "ignoreCase"])),
      field("/valueField", "取值字段", select(["wecom", "empNo"])),
    ],
    values: { attrName: name ?? "", className: "Employee", matchField: "wecom", accountField: "loginCode", match: "exact", valueField: "empNo" },
    errors: [],
    save: { method: "POST" as const, path: "/panel/governance/permission-attributes/save", bodySchema: { type: "object" } },
  };
}

const cleanups: Array<() => void> = [];

beforeAll(async () => {
  await useTemplateCompiler();
  installWorkbenchI18n();
});

afterEach(() => {
  for (const fn of cleanups.splice(0)) fn();
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

async function mountPanel({ definerRefusal }: { definerRefusal?: string } = {}) {
  const { manifest, projections } = buildExpandedPanel();
  const dispatched: Array<{ operationId: string; call?: Record<string, unknown> }> = [];
  const formReads: Array<{ member: string; primaryKey?: string }> = [];
  const { element, template } = codedPanelTarget(panelHtml);
  document.body.append(element);
  let mounted: DirectPanelMount | undefined;
  const unavailable = definerRefusal ? { unavailable: { reason: definerRefusal } } : {};

  const panelSdk = panelModuleFor({
    manifest: manifest as never,
    element,
    template,
    install(app) {
      app.use(workbenchI18n());
      provideGlobalConfig(Vue.computed(() => ({ locale: zhCn })), app, true);
    },
    mounted(m) { mounted = m; },
    run: {
      pageKey: "permissions-user-attributes",
      url: () => "/permissions/user-attributes",
      label: () => "用户属性",
      initial: {},
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => { throw reason instanceof Error ? reason : new Error(String(reason)); },
      notify: vi.fn(),
      confirmLeaveUnsaved: vi.fn().mockResolvedValue(true),
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-user-attributes" },
    messages: panelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: vi.fn().mockResolvedValue(undefined),
    expandPageComposer: () => {},
    confirmOperation: async (preparation: { intentId: string; operationId: string }) => ({
      decision: "confirm" as const,
      response: { kind: "dispatched" as const, intentId: preparation.intentId, outcome: {
        kind: "success" as const, message: "ok", data: { id: "工号" },
        affected: { objects: [{ objectType: PERMISSION_ATTRIBUTE, primaryKey: "工号" }], objectTypes: [PERMISSION_ATTRIBUTE] },
      } },
    }),
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => { throw new Error("No nested panels"); },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as { operationId: string; call?: Record<string, unknown> };
          dispatched.push(payload);
          const intentId = `00000000-0000-4000-8000-${String(dispatched.length).padStart(12, "0")}`;
          return new Response(JSON.stringify({ intentId, operationId: payload.operationId, label: payload.operationId, confirmation: { kind: "none" } }),
            { status: 200, headers: { "Content-Type": "application/json" } });
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      },
    } as never,
    read: async (request) => {
      const member = request.memberPath?.[0]?.member ?? "";
      if ("operations" in request && request.operations === true) {
        if (member === "attributesList") return { status: "ready", value: { deleteAttribute: {
          handlerRef: DELETE_PERMISSION_ATTRIBUTE, label: "删除用户属性", kind: "action", effect: "write", batch: false,
          target: { source: "row" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" }, ...unavailable,
        } } as never };
        if (member === "createAttributeForm" || member === "editAttributeForm") return { status: "ready", value: { save: {
          handlerRef: `${PERMISSION_ATTRIBUTE}.save`, label: "保存用户属性", kind: "form.save", effect: "write", batch: false,
          target: { source: "draft", slot: member }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" },
          ...unavailable,
        } } as never };
        return { status: "ready", value: {} as never };
      }
      if (member === "attributesList") {
        return { status: "ready", value: { rows: ROWS.map(row => ({
          primaryKey: row.attrName, className: PERMISSION_ATTRIBUTE, label: row.attrName, fields: row,
        })), total: ROWS.length } as never };
      }
      if (member === "createAttributeForm") {
        formReads.push({ member });
        return { status: "ready", value: formDescription(null, definerRefusal) as never };
      }
      if (member === "editAttributeForm") {
        const primaryKey = (request as { target?: { primaryKey?: string } }).target?.primaryKey
          ?? (mounted?.instance.state.values.value.selected as { primaryKey?: string } | undefined)?.primaryKey;
        formReads.push({ member, primaryKey });
        return { status: "ready", value: formDescription(primaryKey ?? "", definerRefusal) as never };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(panelModule, { vue: Vue, "@ontomato/sdk/panel": panelSdk });
  await flushPromises();
  cleanups.push(() => mounted?.dispose());
  return { element, mounted: mounted!, dispatched, formReads };
}

describe("governance user attributes built-in panel component", () => {
  it("lists definitions with the hint, creates through the owner form and edits a row with its name fixed", async () => {
    const { element, mounted, dispatched, formReads } = await mountPanel();

    await vi.waitFor(() => expect(element.querySelectorAll("tbody tr")).toHaveLength(2), { timeout: 15_000 });
    expect(element.querySelector('[data-test="attributes-hint"]')?.textContent).toContain("只定义从本体类派生的属性");
    const headers = [...element.querySelectorAll("thead th")].map(th => th.textContent?.trim());
    expect(headers).toEqual(expect.arrayContaining(["属性名", "来源类", "匹配字段", "账号字段", "匹配方式", "取值字段"]));

    const create = element.querySelector<HTMLButtonElement>('[data-test="create-attribute-btn"]')!;
    expect(create.disabled).toBe(false);
    create.click();
    await vi.waitFor(() => expect(document.querySelector(".el-dialog")?.textContent).toContain("来源类"));
    const nameInput = document.querySelector<HTMLInputElement>(".el-dialog input")!;
    nameInput.value = "岗位";
    nameInput.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    const confirm = document.querySelector<HTMLButtonElement>('[data-test="attribute-dialog-confirm-btn"]')!;
    await vi.waitFor(() => expect(confirm.disabled).toBe(false));
    confirm.click();
    await vi.waitFor(() => expect(dispatched.some(call => call.operationId.endsWith(".save"))).toBe(true));
    await vi.waitFor(() => expect(mounted.instance.state.values.value.creating).toBe(false));

    element.querySelector<HTMLTableRowElement>("tbody tr")!.click();
    await flushPromises();
    expect(mounted.instance.state.values.value.selected).toMatchObject({ primaryKey: "工号" });
    await vi.waitFor(() => expect(formReads.some(read => read.member === "editAttributeForm")).toBe(true));
    await vi.waitFor(() => expect(document.querySelector(".el-dialog")?.textContent).toContain("修改用户属性"));
  }, 30_000);

  it("keeps the page readable but disables creating and saving with the owner's reason for who may not define", async () => {
    const { element, mounted } = await mountPanel({ definerRefusal: DEFINER_REASON });

    await vi.waitFor(() => expect(element.querySelectorAll("tbody tr")).toHaveLength(2), { timeout: 15_000 });
    const create = element.querySelector<HTMLButtonElement>('[data-test="create-attribute-btn"]')!;
    await vi.waitFor(() => expect(create.disabled).toBe(true));
    expect(create.getAttribute("title")).toBe(DEFINER_REASON);

    element.querySelector<HTMLTableRowElement>("tbody tr")!.click();
    await flushPromises();
    expect(mounted.instance.state.values.value.selected).toMatchObject({ primaryKey: "工号" });
    const save = await vi.waitFor(() => {
      const button = document.querySelector<HTMLButtonElement>('[data-test="attribute-dialog-confirm-btn"]');
      expect(button).not.toBeNull();
      return button!;
    });
    expect(save.disabled).toBe(true);
    expect(save.getAttribute("title")).toBe(DEFINER_REASON);
  }, 30_000);
});
