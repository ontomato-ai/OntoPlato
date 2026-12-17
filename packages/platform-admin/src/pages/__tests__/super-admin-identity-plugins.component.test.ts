import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SuperAdminIdentityPlugins from "../SuperAdminIdentityPlugins.vue";
import type { DirectorySyncReport, IdentityPluginAdminView, IdentityPluginSyncRun } from "../../api";
import { platformAdminGlobal, platformAdminI18n } from "../../__tests__/harness";

vi.mock("element-plus", async (original) => ({
  ...(await original<object>()),
  ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

const i18n = platformAdminI18n("en");
const t = i18n.global.t;

const adminApi = {
  listIdentityPlugins: vi.fn(),
  previewIdentityPluginDirectory: vi.fn(),
  syncIdentityPluginDirectory: vi.fn(),
  listIdentityPluginDirectoryRuns: vi.fn(),
};

const run: IdentityPluginSyncRun = {
  runId: "run-1",
  pluginId: "campus-cas",
  mode: "SYNC",
  triggerSource: "MANUAL",
  triggeredBy: "superAdmin",
  snapshotId: "snapshot-1",
  status: "PARTIAL",
  startedAtEpochMs: 1_764_556_800_000,
  finishedAtEpochMs: 1_764_556_860_000,
  summaryJson: "{}",
  errorCode: "PARTIAL_SYNC",
  errorMessage: "one domain failed",
};

const plugin: IdentityPluginAdminView = {
  id: "campus-cas",
  enabled: true,
  order: 1,
  status: "READY",
  allowedCapabilities: ["redirect", "directory"],
  effectiveCapabilities: ["redirect", "directory"],
  pluginVersion: "1.2.0",
  displayName: { en: "Campus CAS", "zh-CN": "校园统一认证" },
  pluginDir: "campus-cas",
  jarName: "campus-cas-1.2.0.jar",
  declaredApiVersion: "1",
  expectedApiVersion: 1,
  lastError: null,
  authPolicy: {
    autoProvision: true,
    provisionDomainIds: ["A"],
    provisionRoleNames: ["user"],
    allowedDomains: ["A"],
  },
  directoryPolicy: {
    cron: "0 2 * * *",
    targetDomainIds: ["A", "B"],
    allowGlobalAccountDelete: false,
    allowDomainMembershipRevoke: true,
  },
  latestRun: run,
};

const report: DirectorySyncReport = {
  runId: "run-2",
  pluginId: "campus-cas",
  mode: "PREVIEW",
  status: "PARTIAL",
  snapshotId: "snapshot-2",
  startedAt: "2026-12-01T08:00:00Z",
  finishedAt: "2026-12-01T08:01:00Z",
  domains: [
    {
      domainId: "A",
      status: "SUCCESS",
      organizationsCreated: 2,
      organizationsDeleted: 1,
      accountsCreated: 3,
      accountsJoined: 4,
      membershipsChanged: 5,
      attributesChanged: 6,
      domainMembershipsRevoked: 1,
      orgsWithoutRoleGrants: [["HQ", "College"]],
      warnings: ["subtree ignored"],
      skipped: [{ who: "alice", domainId: "A", reason: "built-in account is protected" }],
      error: null,
    },
  ],
  globalAccountsDeleted: 0,
  warnings: ["global warning"],
  skipped: [{ who: "external-root", domainId: null, reason: "outside managed scope" }],
  errorCode: null,
  errorMessage: null,
};

const wrappers: ReturnType<typeof mount>[] = [];

async function mountPage(options: { i18n?: ReturnType<typeof platformAdminI18n>; domainNames?: Record<string, string> } = {}) {
  const wrapper = mount(SuperAdminIdentityPlugins, {
    props: { domainNames: options.domainNames ?? {} },
    global: platformAdminGlobal(adminApi, { i18n: options.i18n ?? i18n }),
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

const actionButton = (wrapper: ReturnType<typeof mount>, key: string) =>
  wrapper.findAll("button").find((button) => button.text() === t(key))!;

beforeEach(() => {
  vi.clearAllMocks();
  adminApi.listIdentityPlugins.mockResolvedValue({ success: true, data: [plugin] });
  adminApi.previewIdentityPluginDirectory.mockResolvedValue({ success: true, data: report });
  adminApi.syncIdentityPluginDirectory.mockResolvedValue({ success: true, data: { ...report, mode: "SYNC" } });
  adminApi.listIdentityPluginDirectoryRuns.mockResolvedValue({ success: true, data: [run] });
});

afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  document.body.innerHTML = "";
});

describe("super admin identity plugins", () => {
  it("lists registered plugins with status, capabilities, policy summary and latest sync without secrets", async () => {
    const wrapper = await mountPage();
    expect(adminApi.listIdentityPlugins).toHaveBeenCalledOnce();
    const text = wrapper.text();
    expect(text).toContain("Campus CAS");
    expect(text).toContain("campus-cas");
    expect(text).toContain("Ready");
    expect(text).toContain(t("superAdmin.identityPlugins.capabilityRedirect"));
    expect(text).toContain(t("superAdmin.identityPlugins.capabilityDirectory"));
    expect(text).toContain("Version 1.2.0");
    expect(text).toContain("Plugin directory campus-cas");
    expect(text).toContain("JAR campus-cas-1.2.0.jar");
    expect(text).toContain("Declared API version 1");
    expect(text).toContain("Expected API version 1");
    expect(text).toContain("2 target domains");
    expect(text).toContain("Schedule 0 2 * * *");
    expect(text).toContain("Auto-provisioning on");
    expect(text).toContain("Partial success");
    expect(text).not.toContain("READY");
    expect(text).not.toContain("PARTIAL");
    expect(text).not.toContain("sharedSecret");
  });

  it("localizes every known plugin load status and falls back safely in Chinese and English", async () => {
    const statuses = ["READY", "DISABLED", "UNCONFIGURED", "INCOMPATIBLE", "FAILED", "MISSING", "NOT_FOUND", "FUTURE"];
    adminApi.listIdentityPlugins.mockResolvedValue({
      success: true,
      data: statuses.map((status, index) => ({
        ...plugin,
        id: `status-${index}`,
        status,
        displayName: { en: `Status ${index}` },
        effectiveCapabilities: [],
        latestRun: null,
      })),
    });

    const expectations = [
      ["zh-CN", ["就绪", "已停用", "未登记", "不兼容", "失败", "缺失", "未加载", "未知状态"]],
      ["en", ["Ready", "Disabled", "Unregistered", "Incompatible", "Failed", "Missing", "Not loaded", "Unknown status"]],
    ] as const;
    for (const [locale, expected] of expectations) {
      const wrapper = await mountPage({ i18n: platformAdminI18n(locale) });
      const text = wrapper.text();
      for (const label of expected) expect(text).toContain(label);
      for (const status of statuses) expect(text).not.toContain(status);
    }
  });

  it("shows directory operations only for plugins whose effective capabilities include directory", async () => {
    adminApi.listIdentityPlugins.mockResolvedValue({
      success: true,
      data: [
        plugin,
        { ...plugin, id: "password-only", displayName: { en: "Password Only" }, effectiveCapabilities: ["password"], latestRun: null },
      ],
    });
    const wrapper = await mountPage();
    const buttons = wrapper.findAll("button");
    expect(buttons.filter((button) => button.text() === t("superAdmin.identityPlugins.previewSync"))).toHaveLength(1);
    expect(buttons.filter((button) => button.text() === t("superAdmin.identityPlugins.syncNow"))).toHaveLength(1);
    expect(buttons.filter((button) => button.text() === t("superAdmin.identityPlugins.syncHistory"))).toHaveLength(1);
    expect(wrapper.text()).not.toContain("Refresh Manifest");
  });

  it("shows the plugin load reason with the load status", async () => {
    adminApi.listIdentityPlugins.mockResolvedValue({
      success: true,
      data: [{
        ...plugin,
        status: "FAILED",
        effectiveCapabilities: [],
        lastError: "entry class failed to initialize",
        latestRun: null,
      }],
    });

    const wrapper = await mountPage();
    expect(wrapper.text()).toContain("Failed");
    expect(wrapper.text()).toContain("entry class failed to initialize");
  });

  it("shows an unregistered plugin directory without platform policies", async () => {
    adminApi.listIdentityPlugins.mockResolvedValue({
      success: true,
      data: [{
        ...plugin,
        status: "UNCONFIGURED",
        allowedCapabilities: [],
        effectiveCapabilities: [],
        pluginVersion: null,
        authPolicy: null,
        directoryPolicy: null,
        latestRun: null,
      }],
    });

    const wrapper = await mountPage();
    const text = wrapper.text();
    expect(text).toContain("Unregistered");
    expect(text).toContain("Plugin directory campus-cas");
    expect(text).toContain("JAR campus-cas-1.2.0.jar");
    expect(text).not.toContain("target domains");
    expect(text).not.toContain("Auto-provisioning");
    expect(wrapper.findAll("button").some((button) => button.text() === t("superAdmin.identityPlugins.previewSync"))).toBe(false);
  });

  it("previews directory sync and shows summary, per-domain metrics, non-blocking role hints, warnings and skipped items", async () => {
    const wrapper = await mountPage();
    await actionButton(wrapper, "superAdmin.identityPlugins.previewSync").trigger("click");
    await flushPromises();
    expect(adminApi.previewIdentityPluginDirectory).toHaveBeenCalledWith("campus-cas");
    const text = wrapper.text();
    expect(text).toContain("Directory sync preview · Campus CAS");
    expect(text).toContain("Read-only preview");
    expect(text).toContain("Partial success");
    expect(text).toContain("Success");
    expect(text).not.toContain("PARTIAL");
    expect(text).not.toContain("SUCCESS");
    expect(text).toContain("snapshot-2");
    expect(text).toContain("Organizations created");
    expect(text).toContain("Organizations deleted");
    expect(text).toContain("HQ / College");
    expect(text).toContain("global warning");
    expect(text).toContain("subtree ignored");
    expect(text).toContain("built-in account is protected");
    expect(text).toContain("outside managed scope");
    expect(wrapper.findAll("button").some((button) => button.text() === t("superAdmin.identityPlugins.confirmSync"))).toBe(false);
  });

  it("localizes platform-generated directory sync warning codes in Chinese and English while preserving custom warnings", async () => {
    const codedReport = {
      ...report,
      warnings: ["GLOBAL_DELETE_DISABLED", "custom top warning"],
      domains: [
        {
          ...report.domains[0],
          warnings: ["DOMAIN_REVOKE_DISABLED"],
        },
      ],
    };

    adminApi.previewIdentityPluginDirectory.mockResolvedValueOnce({ success: true, data: codedReport });
    const zhI18n = platformAdminI18n("zh-CN");
    const zhWrapper = await mountPage({ i18n: zhI18n });
    const zhPreviewBtn = zhWrapper.findAll("button").find((b) => b.text() === zhI18n.global.t("superAdmin.identityPlugins.previewSync"))!;
    await zhPreviewBtn.trigger("click");
    await flushPromises();
    const zhText = zhWrapper.text();
    expect(zhText).toContain("平台策略未开启允许撤出域（directoryPolicy.allowDomainMembershipRevoke=false），已忽略缺席撤域策略（absencePolicy=revoke_domain）");
    expect(zhText).toContain("平台策略未开启允许全局删号（directoryPolicy.allowGlobalAccountDelete=false），已跳过全局离职删号（globalDepartures）");
    expect(zhText).toContain("custom top warning");
    expect(zhText).not.toContain("DOMAIN_REVOKE_DISABLED");
    expect(zhText).not.toContain("GLOBAL_DELETE_DISABLED");

    adminApi.previewIdentityPluginDirectory.mockResolvedValueOnce({ success: true, data: codedReport });
    const enWrapper = await mountPage();
    await actionButton(enWrapper, "superAdmin.identityPlugins.previewSync").trigger("click");
    await flushPromises();
    const enText = enWrapper.text();
    expect(enText).toContain("Ignored absent-member domain revocation (absencePolicy=revoke_domain)");
    expect(enText).toContain("Skipped global departure deletions (globalDepartures)");
    expect(enText).not.toContain("DOMAIN_REVOKE_DISABLED");
    expect(enText).not.toContain("GLOBAL_DELETE_DISABLED");
  });

  it("shows report domain cards as domain name plus id and falls back to the id when no name matches", async () => {
    const unmatched = { ...report.domains[0], domainId: "missing-domain", status: "FAILED" };
    const domains = [report.domains[0], unmatched];
    adminApi.previewIdentityPluginDirectory.mockResolvedValueOnce({
      success: true,
      data: { ...report, domains },
    });
    adminApi.syncIdentityPluginDirectory.mockResolvedValueOnce({
      success: true,
      data: { ...report, mode: "SYNC", domains },
    });
    const wrapper = await mountPage({ domainNames: { A: "Alpha Domain" } });
    const assertDomainCards = () => {
      const cards = wrapper.findAll(".sync-domain-card");
      expect(cards).toHaveLength(2);
      expect(cards[0].find(".sync-domain-title strong").text()).toBe("Alpha Domain");
      expect(cards[0].find(".sync-domain-id").text()).toBe("A");
      expect(cards[1].find(".sync-domain-title strong").text()).toBe("missing-domain");
      expect(cards[1].find(".sync-domain-id").exists()).toBe(false);
    };

    await actionButton(wrapper, "superAdmin.identityPlugins.syncNow").trigger("click");
    await flushPromises();
    assertDomainCards();

    await actionButton(wrapper, "superAdmin.identityPlugins.confirmSync").trigger("click");
    await flushPromises();
    assertDomainCards();
  });

  it("sync now opens the preview first and only the in-report confirmation starts the real sync", async () => {
    const wrapper = await mountPage();
    await actionButton(wrapper, "superAdmin.identityPlugins.syncNow").trigger("click");
    await flushPromises();

    expect(adminApi.previewIdentityPluginDirectory).toHaveBeenCalledWith("campus-cas");
    expect(adminApi.syncIdentityPluginDirectory).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("Directory sync preview · Campus CAS");
    expect(wrapper.text()).toContain("HQ / College");

    await actionButton(wrapper, "superAdmin.identityPlugins.confirmSync").trigger("click");
    await flushPromises();
    expect(adminApi.syncIdentityPluginDirectory).toHaveBeenCalledWith("campus-cas");
    expect(wrapper.text()).toContain("Directory sync result · Campus CAS");
    expect(wrapper.findAll("button").some((button) => button.text() === t("superAdmin.identityPlugins.confirmSync"))).toBe(false);
  });

  it("closing the pre-sync preview leaves the real sync untouched", async () => {
    const wrapper = await mountPage();
    await actionButton(wrapper, "superAdmin.identityPlugins.syncNow").trigger("click");
    await flushPromises();
    await actionButton(wrapper, "common.close").trigger("click");
    await flushPromises();
    expect(adminApi.syncIdentityPluginDirectory).not.toHaveBeenCalled();
  });

  it("opens sync history and lists recent run records", async () => {
    const wrapper = await mountPage();
    await actionButton(wrapper, "superAdmin.identityPlugins.syncHistory").trigger("click");
    await flushPromises();
    expect(adminApi.listIdentityPluginDirectoryRuns).toHaveBeenCalledWith("campus-cas");
    const text = wrapper.text();
    expect(text).toContain("Sync history · Campus CAS");
    expect(text).toContain("Partial success");
    expect(text).toContain("MANUAL");
    expect(text).toContain("superAdmin");
    expect(text).toContain("PARTIAL_SYNC: one domain failed");
  });

  it("shows market artifact version, checksum and pending disk status when supplied", async () => {
    adminApi.listIdentityPlugins.mockResolvedValue({
      success: true,
      data: [{
        ...plugin,
        artifactVersion: "1.2.0+market.3",
        artifactChecksum: "sha256:artifact-checksum",
        pendingStatus: "pending_replace",
      }],
    });

    const wrapper = await mountPage();
    const text = wrapper.text();
    expect(text).toContain(t("superAdmin.identityPlugins.artifactVersion", { version: "1.2.0+market.3" }));
    expect(text).toContain(t("superAdmin.identityPlugins.artifactChecksum", { checksum: "sha256:artifact-checksum" }));
    expect(text).toContain(t("superAdmin.identityPlugins.pendingStatus"));
    expect(text).toContain(t("superAdmin.identityPlugins.pendingReplace"));
  });

  it("renders a pending_enable NOT_FOUND plugin with localized status and pending tag without directory actions", async () => {
    adminApi.listIdentityPlugins.mockResolvedValue({
      success: true,
      data: [{
        id: "fresh-wecom",
        enabled: false,
        order: 0,
        status: "NOT_FOUND",
        allowedCapabilities: [],
        effectiveCapabilities: [],
        pluginVersion: null,
        displayName: {},
        pluginDir: "fresh-wecom",
        jarName: "fresh-wecom-1.0.0.jar",
        declaredApiVersion: "1",
        expectedApiVersion: 1,
        lastError: null,
        authPolicy: null,
        directoryPolicy: null,
        latestRun: null,
        artifactVersion: "1.0.0",
        artifactChecksum: "sha256:abcdef",
        pendingStatus: "pending_enable",
      }],
    });

    const zhI18n = platformAdminI18n("zh-CN");
    const wrapper = await mountPage({ i18n: zhI18n });
    const text = wrapper.text();
    expect(text).toContain("fresh-wecom");
    expect(text).toContain("未加载");
    expect(text).toContain("待启用");
    expect(text).toContain("fresh-wecom-1.0.0.jar");
    expect(text).toContain("1.0.0");
    expect(text).toContain("sha256:abcdef");
    expect(text).not.toContain("NOT_FOUND");
    expect(wrapper.findAll("button").some((button) => button.text() === zhI18n.global.t("superAdmin.identityPlugins.previewSync"))).toBe(false);
    expect(wrapper.findAll("button").some((button) => button.text() === zhI18n.global.t("superAdmin.identityPlugins.syncNow"))).toBe(false);
    expect(wrapper.findAll("button").some((button) => button.text() === zhI18n.global.t("superAdmin.identityPlugins.syncHistory"))).toBe(false);
  });

});
