import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import { createMemoryHistory, createRouter } from "vue-router";
import SuperAdminConsole from "../SuperAdminConsole.vue";
import { enterpriseGlobal, enterpriseI18n } from "../../__tests__/harness";

const i18n = enterpriseI18n();
const t = i18n.global.t;

const dialogs = vi.hoisted(() => ({ confirm: vi.fn(), prompt: vi.fn() }));
const signOut = vi.fn();

const adminApi = {
  listDomainsWithAdmins: vi.fn(async (): Promise<{ success?: boolean; data: unknown[] }> => ({ data: [] })),
  saveDomain: vi.fn(async () => ({ success: true, data: { id: "domain-new" } })),
  searchGlobalAccounts: vi.fn(),
  deleteGlobalAccount: vi.fn(),
  getLoginPublicKey: vi.fn(async () => ({ success: true, data: { publicKey: "instance-public-key" } })),
  resetUserPassword: vi.fn(),
  getHealth: vi.fn(async () => ({ build: { version: "5.0.0-dev-ci425670-gabfaee271df0" } })),
  getSiteAppearance: vi.fn(async () => ({ title: "", favicon: "" })),
  saveSiteAppearance: vi.fn(),
  listIdentityPlugins: vi.fn(async () => ({ success: true, data: [] })),
  refreshIdentityPlugin: vi.fn(),
  previewIdentityPluginDirectory: vi.fn(),
  syncIdentityPluginDirectory: vi.fn(),
  listIdentityPluginDirectoryRuns: vi.fn(),
};
vi.mock("@ontomato/platform-admin", async (importOriginal) => {
  const original = await importOriginal<typeof import("@ontomato/platform-admin")>();
  return {
    ...original,
    systemMonitorPanel: () => Promise.resolve({ template: "<p>SystemMonitor</p>" }),
  };
});
vi.mock("@enterprise/platform-auth-enterprise", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getUserInfo: () => ({ userId: "superAdmin", roles: ["superAdmin"] }),
}));
vi.mock("element-plus", async (original) => ({
  ...(await original<object>()),
  ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
  ElMessageBox: dialogs,
}));
vi.mock("jsencrypt", () => ({
  default: class {
    setPublicKey() {}
    encrypt(value: string) {
      return `encrypted:${value}`;
    }
  },
}));

const accounts = [
  { id: "u1", loginCode: "zhang", userName: "Zhang", domains: [{ id: "A", name: "Domain A" }, { id: "B", name: "Domain B" }] },
  { id: "u2", loginCode: "loner", userName: "Loner", domains: [] },
];

const wrappers: ReturnType<typeof mount>[] = [];
beforeEach(() => {
  vi.mocked(adminApi.searchGlobalAccounts).mockResolvedValue({ success: true, data: { data: accounts, totalRows: 2 } });
  dialogs.confirm.mockResolvedValue("confirm");
});
afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  vi.clearAllMocks();
});

async function mountConsole(query: Record<string, string> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/super-admin", component: SuperAdminConsole }],
  });
  await router.push({ path: "/super-admin", query });
  const base = enterpriseGlobal(adminApi, { i18n, auth: { signOut } });
  const wrapper = mount(SuperAdminConsole, {
    global: { ...base, plugins: [...base.plugins, router] },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return { wrapper, router };
}

const menuItem = (wrapper: ReturnType<typeof mount>, key: string) =>
  wrapper.findAll(".el-menu-item").find((item) => item.text() === t(key))!;
const button = (wrapper: ReturnType<typeof mount>, text: string) =>
  wrapper.findAll("button").filter((candidate) => candidate.text() === text);

describe("超管控制台入口", () => {
  it("左侧为五项，默认是域，当前入口记在 ?section=，系统监控页展示版本与构建号", async () => {
    const { wrapper, router } = await mountConsole();
    expect(wrapper.findAll(".el-menu-item").map((item) => item.text())).toEqual([
      t("superAdmin.domainsSection"),
      t("superAdmin.accountsSection"),
      t("superAdmin.appearanceSection"),
      t("superAdmin.identityPluginsSection"),
      t("nav.systemMonitor"),
    ]);
    // 默认入口是域：页头按当前入口的页名。
    const header = () => wrapper.find(".console-main .platform-page-header");
    expect(header().find(".page-title").text()).toBe(t("superAdmin.domainsSection"));

    await menuItem(wrapper, "nav.systemMonitor").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.section).toBe("services");
    // 系统监控是公共平台的系统监控页，按需加载，并在顶部展示来自 /api/health 的版本与构建号。
    await vi.waitFor(() => {
      const text = wrapper.find(".console-page").text();
      expect(text).toContain("SystemMonitor");
      expect(text).toContain(`${t("hotData.productVersionColon")}5.0.0-dev`);
      expect(text).toContain(`${t("hotData.productBuildColon")}5.0.0-dev-ci425670-gabfaee271df0`);
    });
  });

  it("旧的 ?section=license 回落到默认的域入口", async () => {
    const { wrapper } = await mountConsole({ section: "license" });
    expect(wrapper.find(".console-main .platform-page-header .page-title").text()).toBe(t("superAdmin.domainsSection"));
  });

  it("页签外观是控制台入口之一", async () => {
    const { wrapper } = await mountConsole({ section: "appearance" });
    expect(wrapper.find(".console-main .platform-page-header .page-title").text()).toBe(t("superAdmin.appearanceSection"));
    await flushPromises();
    expect(wrapper.find(".tab-appearance-card").exists()).toBe(true);
  });

  it("身份插件位于外观与系统监控之间，页头刷新按钮重新拉取列表", async () => {
    const { wrapper } = await mountConsole({ section: "identity-plugins" });
    await flushPromises();
    expect(wrapper.find(".console-main .platform-page-header .page-title").text()).toBe(t("superAdmin.identityPluginsSection"));
    expect(wrapper.find(".console-main .platform-page-header .page-description").text()).toBe(t("superAdmin.descriptions.identityPlugins"));
    expect(wrapper.find(".identity-plugins-table").exists()).toBe(true);
    expect(adminApi.listIdentityPlugins).toHaveBeenCalledTimes(1);

    await button(wrapper, t("common.refresh"))[0].trigger("click");
    await flushPromises();
    expect(adminApi.listIdentityPlugins).toHaveBeenCalledTimes(2);
  });
});

describe("超管控制台域", () => {
  it("域 ID 可一键复制", async () => {
    vi.mocked(adminApi.listDomainsWithAdmins).mockResolvedValueOnce({
      data: [{ id: "domain-a", name: "Domain A", admins: [] }],
    });
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    const { wrapper } = await mountConsole();
    const idCell = wrapper.find(".el-table__body .copyable-id");
    expect(idCell.text()).toBe("domain-a");

    await idCell.find(`button[aria-label="${t("common.copy")}"]`).trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith("domain-a");
    expect(ElMessage.success).toHaveBeenCalledWith(t("common.copiedToClipboard"));
    writeText.mockRestore();
  });

  it("域管理员列列出各域的管理员及可复制的用户 ID，没有管理员显示占位", async () => {
    vi.mocked(adminApi.listDomainsWithAdmins).mockResolvedValueOnce({
      success: true,
      data: [
        {
          id: "domain-a",
          name: "Domain A",
          admins: [
            { id: "user-1", loginCode: "alice", userName: "Alice" },
            { id: "user-2", loginCode: "bob", userName: "bob" },
          ],
        },
        { id: "domain-b", name: "Domain B", admins: [] },
      ],
    });
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    const { wrapper } = await mountConsole();
    const rows = wrapper.findAll(".el-table__body tr");
    const admins = rows[0].findAll(".domain-admin");
    expect(admins.map((admin) => admin.find(".admin-login").text())).toEqual(["alice", "bob"]);
    expect(admins.map((admin) => admin.find(".admin-name").exists())).toEqual([true, false]);
    expect(admins[0].find(".admin-name").text()).toBe("Alice");
    expect(admins.map((admin) => admin.find(".copyable-id-value").text())).toEqual(["user-1", "user-2"]);
    expect(rows[1].find(".domain-admins").exists()).toBe(false);

    await admins[1].find(`button[aria-label="${t("common.copy")}"]`).trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith("user-2");
    writeText.mockRestore();
  });

  it("新建域必填域管理员密码，使用实例公钥加密并遇换钥自动重试一次", async () => {
    vi.mocked(adminApi.saveDomain)
      .mockRejectedValueOnce(Object.assign(new Error("key rotated"), { body: { data: "AUTH_KEY_EXPIRED" } }))
      .mockResolvedValueOnce({ success: true, data: { id: "domain-c" } });
    const { wrapper } = await mountConsole();

    await button(wrapper, t("superAdmin.createDomain"))[0].trigger("click");
    await flushPromises();

    const inputs = wrapper.findAll(".admin-dialog input");
    const okBtn = () => button(wrapper, t("common.ok"))[0];
    expect(okBtn().attributes("disabled")).toBeDefined();

    await inputs[0].setValue("Finance");
    await inputs[1].setValue("fin-admin");
    await flushPromises();
    // 缺少域管理员密码时仍不可提交
    expect(okBtn().attributes("disabled")).toBeDefined();

    await inputs[2].setValue("Fin@2026!");
    await flushPromises();
    expect(okBtn().attributes("disabled")).toBeUndefined();

    await okBtn().trigger("click");
    await flushPromises();

    expect(adminApi.getLoginPublicKey).toHaveBeenCalledTimes(2);
    expect(adminApi.saveDomain).toHaveBeenCalledTimes(2);
    expect(adminApi.saveDomain).toHaveBeenLastCalledWith({
      editingId: "",
      name: "Finance",
      description: "",
      adminLoginCode: "fin-admin",
      adminPassword: "encrypted:Fin@2026!",
    });
  });
});

describe("超管控制台账号", () => {
  it("分页列出账号及所属域，没有域的显示无域；按关键字查询回到第一页", async () => {
    const { wrapper } = await mountConsole({ section: "accounts" });
    expect(adminApi.searchGlobalAccounts).toHaveBeenCalledWith("", 1, 20);
    const rows = wrapper.findAll(".el-table__body tr");
    expect(rows.map((row) => row.findAll(".el-tag").map((tag) => tag.text()))).toEqual([
      ["Domain A", "Domain B"],
      [],
    ]);
    expect(rows[1].text()).toContain(t("superAdmin.noDomain"));

    await wrapper.find(".account-search input").setValue("  zh ");
    await button(wrapper, t("common.query"))[0].trigger("click");
    await flushPromises();
    expect(adminApi.searchGlobalAccounts).toHaveBeenLastCalledWith("zh", 1, 20);
  });

  it("删除全局账号先确认，删除后重新加载", async () => {
    vi.mocked(adminApi.deleteGlobalAccount).mockResolvedValue({ success: true });
    const { wrapper } = await mountConsole({ section: "accounts" });
    await button(wrapper, t("domainAccess.deleteGlobal"))[1].trigger("click");
    await flushPromises();
    expect(dialogs.confirm).toHaveBeenCalled();
    expect(adminApi.deleteGlobalAccount).toHaveBeenCalledWith("u2");
    expect(adminApi.searchGlobalAccounts).toHaveBeenCalledTimes(2);
  });

  it("重置密码先拉取实例公钥再加密调管理员重置接口，遇重启换钥自动重试一次", async () => {
    dialogs.prompt.mockResolvedValue({ value: "new-secret", action: "confirm" });
    vi.mocked(adminApi.resetUserPassword)
      .mockRejectedValueOnce(Object.assign(new Error("key rotated"), { body: { data: "AUTH_KEY_EXPIRED" } }))
      .mockResolvedValueOnce({ success: true });
    const { wrapper } = await mountConsole({ section: "accounts" });
    await button(wrapper, t("hotData.resetPassword"))[0].trigger("click");
    await flushPromises();
    expect(adminApi.getLoginPublicKey).toHaveBeenCalledTimes(2);
    expect(adminApi.resetUserPassword).toHaveBeenCalledTimes(2);
    expect(adminApi.resetUserPassword).toHaveBeenLastCalledWith({ userId: "u1", newPasswd: "encrypted:new-secret" });
  });
});
