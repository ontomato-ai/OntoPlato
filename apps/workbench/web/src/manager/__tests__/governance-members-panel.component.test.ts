import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import {
  ADD_USER_MEMBER,
  ISSUE_USER_API_KEY_BATCH,
  REMOVE_USER,
  RESET_USER_PASSWORD,
  REVOKE_USER_API_KEY,
  USER,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { panelRowOperationKey } from "@ontomato/contracts/panel-projection";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget, runPanelModule, useTemplateCompiler } from "@ontomato/panel-runtime";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import membersPanelSource from "../../../../../../packages/builtin-panels/governance/governance-members/panel.json";
import membersPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-members/panel.html?raw";
import membersPanelModule from "../../../../../../packages/builtin-panels/governance/governance-members/panel.mjs?raw";

const STAMP = "2026-12-11T00:00:00.000Z";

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
          batch: op === REMOVE_USER,
          target: op.endsWith(".save")
            ? { source: "draft" as const, objectType: id }
            : op === ADD_USER_MEMBER || op === ISSUE_USER_API_KEY_BATCH
              ? { source: "none" as const }
              : { source: "input" as const, input: "user", objectType: id },
          input:
            op === ADD_USER_MEMBER
              ? [
                  { name: "userId", label: "用户", required: false, schema: { type: "string" } },
                  { name: "loginCode", label: "登录账号", required: false, schema: { type: "string" } },
                  { name: "roleIds", label: "角色", required: false, schema: { type: "array", items: { type: "string" } } },
                ]
              : op === ISSUE_USER_API_KEY_BATCH
                ? [
                    { name: "scope", label: "范围", required: true, schema: { type: "string" } },
                    { name: "userIds", label: "成员", required: false, schema: { type: "array", items: { type: "string" } } },
                    { name: "regenerate", label: "重新签发", required: false, schema: { type: "boolean" } },
                  ]
                : [],
        })),
      },
    ]),
  );

  const { state, members, ...decl } = membersPanelSource.manifest;
  const projections = new Map<string, { status: "ready"; projection: Record<string, unknown> }>();
  const placements: Record<string, unknown> = {};

  const expandedComponents = sdkComponents.map((component) =>
    component.componentId === "OperationButton"
      ? { ...component, config: [{ name: "operation" }] }
      : component,
  );

  for (const [member, def] of Object.entries(members)) {
    const typed = def as { id: string; name?: string; description?: string };
    const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
      state: state as never,
      components: expandedComponents as never,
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

  return { manifest: { ...decl, state, members: placements }, projections };
}

const cleanups: Array<() => void> = [];

beforeAll(() => {
  useTemplateCompiler();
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

async function mountMembersPanel(options?: {
  unavailable?: {
    create?: string;
    addMember?: string;
    batchApiKey?: string;
  };
  addMemberOutcome?: Record<string, unknown>;
}) {
  const { manifest, projections } = buildExpandedPanel();
  const notifyMock = vi.fn();
  const { element, template } = codedPanelTarget(membersPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;
  const memberRow = {
    primaryKey: "u-alice",
    className: USER,
    label: "张三",
    fields: {
      loginCode: "alice",
      userName: "张三",
      roles: [],
      mobileNumber: "",
      email: "alice@example.com",
      apiKeyStatus: "未签发",
    },
  };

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
      pageKey: "permissions-members",
      url: () => "/permissions/members",
      label: () => "成员",
      initial: { detailPath: "/permissions/members/detail", roleDetailPath: "/permissions/roles/detail" },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: notifyMock,
      confirmLeaveUnsaved: vi.fn().mockResolvedValue(true),
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-members" },
    messages: membersPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: vi.fn().mockResolvedValue(undefined),
    expandPageComposer: () => {},
    confirmOperation: async (preparation: { intentId: string; operationId: string }) => ({
      decision: "confirm" as const,
      response: {
        kind: "dispatched" as const,
        intentId: preparation.intentId,
        outcome: (options?.addMemberOutcome ?? { kind: "success", data: { id: "u-bob" } }) as never,
      },
    }),
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as { operationId: string };
          return new Response(
            JSON.stringify({
              intentId: "00000000-0000-4000-8000-000000000001",
              operationId: payload.operationId,
              label: payload.operationId,
              confirmation: { kind: "none" },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (path.endsWith("/dispatch") && init?.method === "POST") {
          return new Response(
            JSON.stringify({
              kind: "dispatched",
              intentId: "00000000-0000-4000-8000-000000000001",
              outcome: options?.addMemberOutcome ?? { kind: "success", data: { id: "u-bob" } },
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
        if (slot === "createForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${USER}.save`,
                label: "创建用户",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(options?.unavailable?.create
                  ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.unavailable.create } }
                  : {}),
              },
            } as never,
          };
        }
        if (slot === "assignRolesForm") {
          // Mirrors the real server: with null target, management-permission refusal is still surfaced while authorized null-target stays omitted.
          return {
            status: "ready",
            value: options?.unavailable?.create
              ? {
                  save: {
                    handlerRef: `${USER}.save`,
                    label: "保存用户",
                    kind: "form.save",
                    effect: "write",
                    batch: false,
                    target: { source: "draft", slot },
                    inputSchema: { type: "object", properties: {} },
                    resultSchema: { type: "object" },
                    unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.unavailable.create },
                  },
                } as never
              : ({} as never),
          };
        }
        if (slot === "addMemberSubmit") {
          return {
            status: "ready",
            value: {
              addMember: {
                handlerRef: ADD_USER_MEMBER,
                label: "加入本域",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "none" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(options?.unavailable?.addMember
                  ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.unavailable.addMember } }
                  : {}),
              },
            } as never,
          };
        }
        if (slot === "batchApiKeySubmit") {
          return {
            status: "ready",
            value: {
              issueApiKeyBatch: {
                handlerRef: ISSUE_USER_API_KEY_BATCH,
                label: "生成并导出",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "none" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(options?.unavailable?.batchApiKey
                  ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.unavailable.batchApiKey } }
                  : {}),
              },
            } as never,
          };
        }
        if (slot === "list") {
          return {
            status: "ready",
            value: {
              resetPassword: {
                handlerRef: RESET_USER_PASSWORD,
                label: "重置密码",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "row" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
              revokeApiKey: {
                handlerRef: REVOKE_USER_API_KEY,
                label: "吊销 API Key",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "row" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
              remove: {
                handlerRef: REMOVE_USER,
                label: "移出本域",
                kind: "action",
                effect: "write",
                batch: true,
                target: { source: "row" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "list") {
        const key = panelRowOperationKey({ className: USER, primaryKey: memberRow.primaryKey });
        return {
          status: "ready",
          value: { rows: [memberRow], total: 1 } as never,
          rowOperations: {
            [key]: {
              resetPassword: { available: true },
              revokeApiKey: { available: false, unavailable: { reason: "无 API Key" } },
              remove: { available: true },
            },
          } as never,
        };
      }
      if (slot === "addAccountPicker") {
        return { status: "ready", value: { options: [{ primaryKey: "u-bob", value: "u-bob", label: "bob" }] } as never };
      }
      if (slot === "addRolePicker") {
        return { status: "ready", value: { rows: [], total: 0 } as never };
      }
      return { status: "ready", value: {} as never };
    },
  });

  await runPanelModule(membersPanelModule, { vue: Vue, "@ontomato/sdk/panel": panelSdk });
  await flushPromises();
  await Vue.nextTick();
  cleanups.push(() => mounted?.dispose());

  return { element, mounted: mounted!, notifyMock };
}

describe("governance-members panel availability and refusal handling", () => {
  it("disables create, add-existing, assign-roles (before selecting a member), and batch API key with Java reasons", async () => {
    const saveReason = "需要「成员管理」的更改权限。";
    const addReason = "需要「添加已有账号」权限。";
    const apiKeyReason = "需要「成员 API Key 签发与吊销」权限。";
    const { element } = await mountMembersPanel({
      unavailable: {
        create: saveReason,
        addMember: addReason,
        batchApiKey: apiKeyReason,
      },
    });

    await vi.waitFor(async () => {
      await flushPromises();
      const createBtn = element.querySelector<HTMLButtonElement>('[data-test="create-member-btn"]');
      const addBtn = element.querySelector<HTMLButtonElement>('[data-test="add-existing-member-btn"]');
      const batchBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find((btn) =>
        btn.textContent?.includes("批量生成并导出 API Key"),
      );
      const assignBtn = element.querySelector<HTMLButtonElement>('[data-local-action="assignRoles"]');

      expect(createBtn?.disabled).toBe(true);
      expect(createBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(saveReason);
      expect(addBtn?.disabled).toBe(true);
      expect(addBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(addReason);
      expect(batchBtn?.disabled).toBe(true);
      expect(batchBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(apiKeyReason);
      expect(assignBtn?.disabled).toBe(true);
      expect(assignBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(saveReason);
    }, { timeout: 5000 });
  });

  it("routes addMember management refusal to top notification instead of inline error in the dialog", async () => {
    const refusalMessage = "你没有执行此管理操作的权限。";
    const { mounted } = await mountMembersPanel({
      addMemberOutcome: {
        kind: "refusal",
        code: "MANAGEMENT_FORBIDDEN",
        message: refusalMessage,
      },
    });

    mounted.instance.state.setState({
      addingMember: true,
      addAccount: { className: USER, primaryKey: "u-bob" },
    });
    await flushPromises();
    await Vue.nextTick();

    const submitBtn = await vi.waitFor(() => {
      const btn = document.body.querySelector<HTMLButtonElement>(".members-dialog-footer .sdk-operation-button button");
      if (!btn || btn.disabled) throw new Error("addMemberSubmit button not ready");
      return btn;
    }, { timeout: 5000 });
    submitBtn.click();

    await vi.waitFor(() => {
      const messages = [...document.querySelectorAll(".el-message")].map((entry) => entry.textContent?.trim());
      expect(messages).toContain(refusalMessage);
    }, { timeout: 5000 });
    expect(document.body.querySelector('.members-dialog-footer .sdk-operation-button [role="alert"]')).toBeNull();
  });
});
