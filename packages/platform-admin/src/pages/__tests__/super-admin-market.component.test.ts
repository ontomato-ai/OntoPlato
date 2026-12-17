import { defineComponent, h } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import { createMemoryHistory, createRouter, RouterLink } from "vue-router";
import { providePageActions } from "@ontomato/platform-shell";
import SuperAdminMarket from "../SuperAdminMarket.vue";
import { formatProduct, installedJavaPluginId } from "../../components/market-format";
import { PlatformHttpError } from "../../api";
import { platformAdminGlobal, platformAdminI18n } from "../../__tests__/harness";

vi.mock("element-plus", async (original) => ({
  ...(await original<object>()),
  ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

const i18n = platformAdminI18n("en");
const t = i18n.global.t;

const packageId = "example:component-package:charts";
const pluginId = "example:identity-plugin:cas";
const instanceId = "00000000-4000-8000-8000-000000000001";

const adminApi = {
  getMarketDeploymentSources: vi.fn(),
  getMarketDeploymentCatalog: vi.fn(),
  getMarketDeploymentCatalogEntry: vi.fn(),
  getMarketDeploymentCatalogVersions: vi.fn(),
  downloadMarketDeploymentBundle: vi.fn(),
  getMarketDeploymentInstallations: vi.fn(),
  inspectMarketDeploymentPackages: vi.fn(),
  preflightMarketDeploymentFiles: vi.fn(),
  applyMarketDeploymentFiles: vi.fn(),
  preflightMarketDeploymentSource: vi.fn(),
  applyMarketDeploymentSource: vi.fn(),
  getMarketDeploymentUpgradeCandidates: vi.fn(),
  preflightMarketDeploymentUninstall: vi.fn(),
  uninstallMarketDeploymentInstallation: vi.fn(),
};


interface TestCatalogItem {
  source: string;
  id: string;
  kind: string;
  maintainer: { name: string; contact?: string };
  version: string;
  title: string;
  description: string;
  platformRange: string;
  provides: string[];
  archive: { path: string; sha256: string };
  versionCount: number;
  compatible: boolean | null;
  installSupported: boolean;
  installUnavailableReason?: string;
  installedCount: number;
}

function catalogItem(overrides: Partial<TestCatalogItem> = {}): TestCatalogItem {
  return {
    source: "public",
    id: packageId,
    kind: "component-package",
    maintainer: { name: "Example", contact: "https://example.com" },
    version: "1.1.0",
    title: "Charts",
    description: "Reusable charts",
    platformRange: "^5.1.0",
    provides: ["charts"],
    archive: { path: "market-example-component-package-charts/package.zip", sha256: "sha256:abc" },
    versionCount: 2,
    compatible: true,
    installSupported: true,
    installedCount: 0,
    ...overrides,
  };
}

const componentItem = catalogItem();
const pluginItem = catalogItem({
  id: pluginId,
  kind: "identity-plugin",
  version: "2.0.0",
  title: "CAS sign-in",
  description: "Campus CAS",
  compatible: null,
  installSupported: false,
  installUnavailableReason: "No market owner supports identity-plugin",
});
const adapterId = "example:data-adapter:warehouse-connectors";
const adapterItem = catalogItem({
  id: adapterId,
  kind: "data-adapter",
  version: "2.1.0",
  title: "Warehouse connectors",
  description: "Warehouse connectors",
  compatible: null,
  installSupported: false,
  installUnavailableReason: "No market owner supports data-adapter",
});

const installation = {
  instanceId,
  id: packageId,
  title: "Charts",
  version: "1.0.0",
  platformRange: "^5.1.0",
  checksum: "sha256:abc",
  sourceLevel: "public",
  acquisition: "source",
  scope: { kind: "deployment" },
  inputs: {},
  products: [{ kind: "COMPONENT_PACKAGE", id: "platform-package:example/charts", version: "1", ownership: "installed" }],
  grants: [],
};

const dependencyInstallation = {
  ...installation,
  instanceId: "00000000-4000-8000-8000-000000000002",
  id: "example:component-package:dependencies",
  title: "Chart dependencies",
  version: "1.2.0",
};

const identityInstanceId = "00000000-4000-8000-8000-000000000003";
const adapterInstanceId = "00000000-4000-8000-8000-000000000004";

const identityInstallation = {
  ...installation,
  instanceId: identityInstanceId,
  id: "example:identity-plugin:cas-sso",
  title: "CAS sign-in",
  version: "1.0.0",
  products: [{ kind: "identity-plugin", id: "campus-cas", version: "1", ownership: "installed" }],
};

const adapterInstallation = {
  ...installation,
  instanceId: adapterInstanceId,
  id: "example:data-adapter:warehouse-connectors",
  title: "Warehouse connectors",
  version: "1.0.0",
  products: [{ kind: "data-adapter", id: "warehouse-connectors", version: "1", ownership: "installed" }],
};

function runtimeFact(overrides: Record<string, unknown> = {}) {
  return {
    kind: "identity-plugin",
    pluginId: "campus-cas",
    runtimeStatus: "loaded",
    nativeStatus: "READY",
    loadedMarketId: "example:identity-plugin:cas-sso",
    loadedVersion: "1.0.0",
    loadedChecksum: "sha256:live",
    jarName: "campus-cas-1.0.0.jar",
    declaredApiVersion: "1",
    expectedApiVersion: 1,
    capabilities: ["redirect"],
    pendingStatus: "active",
    diskPresent: true,
    diskMarketId: "example:identity-plugin:cas-sso",
    diskVersion: "1.0.0",
    diskChecksum: "sha256:live",
    restartRequired: false,
    ...overrides,
  };
}

function installationsPayload(installations: unknown[], plugins: unknown[] = [], runtimeOverrides: Record<string, unknown> = {}) {
  return {
    canRead: true,
    canChange: true,
    scope: { kind: "deployment" },
    installations,
    firstPublicationOptions: null,
    pluginRuntime: { readable: true, plugins, ...runtimeOverrides },
  };
}

function partialApplyError(ownerApplied = false): PlatformHttpError {
  return new PlatformHttpError(
    "Package recording failed",
    409,
    "MARKET_PACKAGE_OPERATION_FAILED",
    {
      completed: [{ installation: dependencyInstallation, restartRequired: false }],
      failed: { id: packageId, version: "1.1.0" },
      ownerApplied,
    },
  );
}

function expectPartialApplyDetailsVisible(ownerApplied = false): void {
  expect(document.body.textContent).toContain(t("superAdmin.market.applyPartialFailureTitle"));
  expect(document.body.textContent).toContain(packageId);
  expect(document.body.textContent).toContain("Chart dependencies");
  expect(document.body.textContent).toContain(t(ownerApplied ? "superAdmin.market.applyOwnerApplied" : "superAdmin.market.applyOwnerNotApplied"));
}

function planStep(version = "1.1.0", overrides: Record<string, unknown> = {}) {
  return {
    artifact: { id: packageId, version },
    title: "Charts",
    description: "Reusable charts",
    scope: { kind: "deployment" },
    inputs: [],
    issues: [],
    impacts: [],
    ...overrides,
  };
}

function entryFor(id: string, version?: string) {
  const item = id === pluginId ? pluginItem : id === adapterId ? adapterItem : componentItem;
  return {
    canChange: true,
    scope: { kind: "deployment" },
    source: item.source,
    entry: { id: item.id, kind: item.kind, maintainer: item.maintainer },
    release: {
      version: version ?? item.version,
      platformRange: item.platformRange,
      title: item.title,
      description: item.description,
      provides: item.provides,
      inputs: [],
      archived: false,
      recommended: true,
      compatible: item.compatible,
    },
    hasArchivedVersions: false,
    versionCount: item.versionCount,
    hasOtherVersions: item.versionCount > 1,
    compatible: item.compatible,
    installSupported: item.installSupported,
    ...(item.installUnavailableReason ? { installUnavailableReason: item.installUnavailableReason } : {}),
    installedCount: item.installedCount,
  };
}

const MarketHarness = defineComponent({
  setup() {
    const actions = providePageActions();
    return () => h("div", [
      h(SuperAdminMarket),
      h("div", { class: "test-page-actions" }, (actions.value?.actions ?? []).map(action => h("button", {
        type: "button",
        class: `test-action-${action.id}`,
        disabled: action.disabled,
        onClick: () => action.onClick(),
      }, action.label))),
    ]);
  },
});

const wrappers: Array<{ unmount(): void }> = [];

async function mountPage() {
  const blankRoute = Object.assign(() => h("div"), { displayName: "BlankRoute" });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", component: blankRoute },
      { path: "/super-admin", component: blankRoute },
    ],
  });
  const globalOptions = platformAdminGlobal(adminApi, { i18n });
  const wrapper = mount(MarketHarness, {
    attachTo: document.body,
    global: {
      ...globalOptions,
      plugins: [...globalOptions.plugins, router],
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

function resetDefaults() {
  adminApi.getMarketDeploymentSources.mockResolvedValue({
    publicConfigured: true,
    privateConfigured: false,
    platformVersion: "5.1.0-dev.1",
    platformCoreVersion: "5.1.0",
  });
  adminApi.getMarketDeploymentCatalog.mockResolvedValue({
    canChange: true,
    items: [componentItem, pluginItem],
    diagnostics: ["Public catalog is refreshing"],
  });
  adminApi.getMarketDeploymentInstallations.mockResolvedValue({
    canRead: true,
    canChange: true,
    scope: { kind: "deployment" },
    installations: [installation],
    firstPublicationOptions: null,
  });
  adminApi.getMarketDeploymentCatalogEntry.mockImplementation(async (_source: string, id: string, version?: string) => entryFor(id, version));
  adminApi.getMarketDeploymentCatalogVersions.mockImplementation(async (_source: string, id: string) => {
    const item = id === pluginId ? pluginItem : id === adapterId ? adapterItem : componentItem;
    return {
      entry: { id, kind: item.kind, maintainer: { name: "Example" } },
      versions: item === componentItem
        ? [
          { ...entryFor(id).release, version: "1.1.0", recommended: true },
          { ...entryFor(id).release, version: "1.0.0", recommended: false },
        ]
        : [{ ...entryFor(id).release, version: item.version, recommended: true }],
    };
  });
  adminApi.preflightMarketDeploymentSource.mockResolvedValue({
    source: "public",
    artifact: { id: packageId, version: "1.1.0" },
    coordinates: [{ source: "public", id: packageId, version: "1.1.0" }],
    plan: [planStep()],
  });
  adminApi.applyMarketDeploymentSource.mockResolvedValue({
    completed: [{ installation, restartRequired: false }],
  });
  adminApi.inspectMarketDeploymentPackages.mockResolvedValue({
    packages: [{
      id: packageId,
      version: "1.1.0",
      kind: "component-package",
      title: "Charts",
      description: "Reusable charts",
    }],
    root: { id: packageId, version: "1.1.0" },
  });
  adminApi.preflightMarketDeploymentFiles.mockResolvedValue([planStep()]);
  adminApi.applyMarketDeploymentFiles.mockResolvedValue({
    completed: [{ installation: { ...installation, version: "1.1.0" }, restartRequired: false }],
  });
  adminApi.getMarketDeploymentUpgradeCandidates.mockResolvedValue({
    installation,
    recommendedVersion: "1.1.0",
    candidates: [{ source: "public", version: "1.1.0", platformRange: "^5.1.0", title: "Charts", description: "", compatible: true }],
    sourceErrors: [],
  });
  adminApi.preflightMarketDeploymentUninstall.mockResolvedValue({ installation, issues: [], impacts: [] });
  adminApi.uninstallMarketDeploymentInstallation.mockResolvedValue({ instanceId, restartRequired: false });
  adminApi.downloadMarketDeploymentBundle.mockResolvedValue({ blob: new Blob(["zip"], { type: "application/zip" }), filename: "bundle.zip" });
}

beforeEach(() => {
  vi.resetAllMocks();
  resetDefaults();
});

afterEach(() => {
  wrappers.splice(0).forEach(wrapper => wrapper.unmount());
  document.body.innerHTML = "";
});

function elementByButtonText(text: string): HTMLButtonElement {
  const button = [...document.querySelectorAll<HTMLButtonElement>("button")]
    .find(candidate => candidate.textContent?.trim() === text);
  expect(button, `button ${text}`).toBeTruthy();
  return button!;
}

async function clickButton(text: string): Promise<void> {
  elementByButtonText(text).click();
  await flushPromises();
}

async function clickInstalledTab(): Promise<void> {
  const tab = [...document.querySelectorAll<HTMLElement>(".el-tabs__item")]
    .find(candidate => candidate.textContent?.trim() === t("superAdmin.market.installedTab"));
  expect(tab).toBeTruthy();
  tab!.click();
  await flushPromises();
}

function setInputFiles(input: HTMLInputElement, files: File[]): void {
  Object.defineProperty(input, "files", { value: files, configurable: true });
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

function javaPluginGuidance(message: string) {
  return {
    message,
    settingsPath: "Super Admin → Identity Plugins",
    targets: [],
    restartService: "data-engine",
    restartHint: "Restart data-engine before using the plugin.",
    steps: ["Restart data-engine"],
    verifyPath: "/super-admin?section=identity-plugins",
  };
}

function useIdentityInstallationState(initialPlugins: unknown[]) {
  let plugins = initialPlugins;
  let installed: unknown[] = [identityInstallation];
  let runtimeOverrides: Record<string, unknown> = {};
  adminApi.getMarketDeploymentInstallations.mockImplementation(
    async () => installationsPayload(installed, plugins, runtimeOverrides),
  );
  return {
    setPlugins(next: unknown[]) { plugins = next; },
    setInstalled(next: unknown[]) { installed = next; },
    setRuntimeOverrides(next: Record<string, unknown>) { runtimeOverrides = next; },
  };
}

async function performCatalogInstallWithGuidance(message: string): Promise<void> {
  adminApi.applyMarketDeploymentSource.mockResolvedValue({
    completed: [{
      installation: { ...identityInstallation, version: "1.1.0" },
      restartRequired: true,
      guidance: javaPluginGuidance(message),
    }],
  });
  document.querySelector<HTMLElement>(".market-catalog-table .el-table__row")!.click();
  await flushPromises();
  await clickButton(t("superAdmin.market.install"));
  await clickButton(t("superAdmin.market.confirmInstall"));
}

function pendingEnableIdentityFact() {
  return runtimeFact({
    instanceId: identityInstanceId,
    runtimeStatus: "not_found",
    nativeStatus: "NOT_FOUND",
    loadedMarketId: undefined,
    loadedVersion: undefined,
    loadedChecksum: undefined,
    capabilities: undefined,
    pendingStatus: "pending_enable",
    diskVersion: "1.1.0",
    diskChecksum: "sha256:pending",
    restartRequired: true,
  });
}

function pendingRemoveIdentityFact() {
  return runtimeFact({
    instanceId: undefined,
    loadedVersion: "1.1.0",
    loadedChecksum: "sha256:loaded",
    pendingStatus: "pending_remove",
    diskPresent: false,
    diskMarketId: undefined,
    diskVersion: undefined,
    diskChecksum: undefined,
    restartRequired: true,
  });
}

async function clickRefreshAction(): Promise<void> {
  document.querySelector<HTMLButtonElement>(".test-action-refresh")!.click();
  await flushPromises();
}

describe("super admin deployment market", () => {
  it("loads sources, catalog and installations into the installable and installed views", async () => {
    const wrapper = await mountPage();
    expect(adminApi.getMarketDeploymentSources).toHaveBeenCalledOnce();
    expect(adminApi.getMarketDeploymentCatalog).toHaveBeenCalledWith({ source: "all", kind: "all", search: "" });
    expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledOnce();
    expect(wrapper.text()).toContain("Charts");
    expect(wrapper.text()).toContain("CAS sign-in");
    expect(wrapper.text()).toContain("Public catalog is refreshing");
    expect(wrapper.text()).toContain("Component package");
    expect(wrapper.text()).toContain("Identity plugin");
    expect(document.querySelector(".market-source-filter")).toBeNull();

    await clickInstalledTab();
    expect(wrapper.text()).toContain("1.0.0");
    expect(wrapper.text()).toContain("Catalog");
    expect(wrapper.text()).toContain("Deployment");
    expect(wrapper.text()).toContain("COMPONENT_PACKAGE:platform-package:example/charts");
    expect(elementByButtonText(t("superAdmin.market.upgradeOnline"))).toBeTruthy();
    expect(elementByButtonText(t("superAdmin.market.upgradeFromFile"))).toBeTruthy();
    expect(elementByButtonText(t("superAdmin.market.uninstall"))).toBeTruthy();
  });

  it("shows an unsupported plugin kind honestly while keeping the offline bundle action", async () => {
    await mountPage();
    const rows = [...document.querySelectorAll<HTMLElement>(".market-catalog-table .el-table__row")];
    rows[1]!.click();
    await flushPromises();

    expect(adminApi.getMarketDeploymentCatalogEntry).toHaveBeenCalledWith("public", pluginId, "2.0.0");
    expect(document.body.textContent).toContain("No market owner supports identity-plugin");
    await clickButton(t("superAdmin.market.downloadOfflineBundle"));
    expect(adminApi.downloadMarketDeploymentBundle).toHaveBeenCalledWith({
      source: "public",
      id: pluginId,
      version: "2.0.0",
      platformVersion: "5.1.0",
    });
    expect([...document.querySelectorAll<HTMLButtonElement>("button")].some(button => button.textContent?.trim() === t("superAdmin.market.install"))).toBe(false);
  });

  it("opens a catalog detail, preflights an online install and applies it", async () => {
    await mountPage();
    const row = document.querySelector<HTMLElement>(".market-catalog-table .el-table__row");
    row!.click();
    await flushPromises();
    expect(adminApi.getMarketDeploymentCatalogEntry).toHaveBeenCalledWith("public", packageId, "1.1.0");
    expect(adminApi.getMarketDeploymentCatalogVersions).toHaveBeenCalledWith("public", packageId);

    await clickButton(t("superAdmin.market.install"));
    expect(adminApi.preflightMarketDeploymentSource).toHaveBeenCalledWith({
      operation: "install",
      source: "public",
      id: packageId,
      version: "1.1.0",
    });
    expect(document.body.textContent).toContain(t("superAdmin.market.preflightSteps"));
    expect(document.body.textContent).toContain("Reusable charts");

    await clickButton(t("superAdmin.market.confirmInstall"));
    expect(adminApi.applyMarketDeploymentSource).toHaveBeenCalledWith({
      operation: "install",
      source: "public",
      artifact: { id: packageId, version: "1.1.0" },
      coordinates: [{ source: "public", id: packageId, version: "1.1.0" }],
    });
    expect(adminApi.getMarketDeploymentCatalog).toHaveBeenCalledTimes(2);
    expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(2);
  });

  it("disables the catalog install cancel button while applying", async () => {
    let resolveApply: ((value: unknown) => void) | undefined;
    adminApi.applyMarketDeploymentSource.mockImplementationOnce(() => new Promise(resolve => {
      resolveApply = resolve;
    }));
    await mountPage();
    document.querySelector<HTMLElement>(".market-catalog-table .el-table__row")!.click();
    await flushPromises();
    await clickButton(t("superAdmin.market.install"));

    const dialog = document.querySelector<HTMLElement>(".market-source-install-dialog")!;
    const cancelButton = [...dialog.querySelectorAll<HTMLButtonElement>("button")]
      .find(button => button.textContent?.trim() === t("common.cancel"))!;
    expect(cancelButton.disabled).toBe(false);

    await clickButton(t("superAdmin.market.confirmInstall"));
    expect(cancelButton.disabled).toBe(true);

    resolveApply?.({ completed: [{ installation, restartRequired: false }] });
    await flushPromises();
    expect(cancelButton.disabled).toBe(false);
  });

  it("uploads a market ZIP, inspects and preflights it, then applies the file install", async () => {
    await mountPage();
    document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.click();
    await flushPromises();

    const input = document.querySelector<HTMLInputElement>(".market-file-dialog input[type='file']");
    expect(input).toBeTruthy();
    const zip = new File([new Uint8Array([1, 2, 3])], "charts.zip", { type: "application/zip" });
    setInputFiles(input!, [zip]);
    await flushPromises();
    await flushPromises();

    expect(adminApi.inspectMarketDeploymentPackages).toHaveBeenCalledOnce();
    expect(adminApi.preflightMarketDeploymentFiles).toHaveBeenCalledWith(
      { operation: "install", artifact: { id: packageId, version: "1.1.0" } },
      [zip],
    );
    await clickButton(t("superAdmin.market.confirmInstall"));
    expect(adminApi.applyMarketDeploymentFiles).toHaveBeenCalledWith(
      { operation: "install", artifact: { id: packageId, version: "1.1.0" } },
      [zip],
    );
    expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(2);
  });

  it("checks online upgrade candidates, preflights and applies the selected upgrade", async () => {
    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.upgradeOnline"));

    expect(adminApi.getMarketDeploymentUpgradeCandidates).toHaveBeenCalledWith(instanceId);
    await vi.waitFor(() => expect(adminApi.preflightMarketDeploymentSource).toHaveBeenCalledWith({
      operation: "upgrade",
      instanceId,
      source: "public",
      id: packageId,
      version: "1.1.0",
    }));
    await clickButton(t("superAdmin.market.confirmUpgrade"));
    expect(adminApi.applyMarketDeploymentSource).toHaveBeenCalledWith({
      operation: "upgrade",
      instanceId,
      source: "public",
      artifact: { id: packageId, version: "1.1.0" },
      coordinates: [{ source: "public", id: packageId, version: "1.1.0" }],
    });
  });

  it("shows uninstall blocking references and does not enable destructive confirmation", async () => {
    adminApi.preflightMarketDeploymentUninstall.mockResolvedValue({
      installation,
      issues: [{ code: "IN_USE", message: "Still used by Platform charts", reference: "Platform charts", resolution: "Remove the component from the panel first." }],
      impacts: [],
    });
    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));

    expect(adminApi.preflightMarketDeploymentUninstall).toHaveBeenCalledWith(instanceId);
    expect(document.body.textContent).toContain("Still used by Platform charts");
    expect(document.body.textContent).toContain("Remove the component from the panel first.");
    expect(elementByButtonText(t("superAdmin.market.confirmUninstall")).disabled).toBe(true);
    expect(adminApi.uninstallMarketDeploymentInstallation).not.toHaveBeenCalled();
  });

  it("shows partial apply details and refreshes installations when a file apply stops partway", async () => {
    adminApi.applyMarketDeploymentFiles.mockRejectedValue(partialApplyError());
    await mountPage();
    document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.click();
    await flushPromises();

    const input = document.querySelector<HTMLInputElement>(".market-file-dialog input[type='file']");
    const zip = new File([new Uint8Array([1, 2, 3])], "charts.zip", { type: "application/zip" });
    setInputFiles(input!, [zip]);
    await flushPromises();
    await flushPromises();
    await clickButton(t("superAdmin.market.confirmInstall"));

    expectPartialApplyDetailsVisible();
    await vi.waitFor(() => expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(2));
  });

  it("shows partial apply details in the catalog install panel", async () => {
    adminApi.applyMarketDeploymentSource.mockRejectedValue(partialApplyError());
    await mountPage();
    document.querySelector<HTMLElement>(".market-catalog-table .el-table__row")!.click();
    await flushPromises();
    await clickButton(t("superAdmin.market.install"));
    await clickButton(t("superAdmin.market.confirmInstall"));

    expectPartialApplyDetailsVisible();
    expect(document.querySelector('[data-test="source-install-panel"] [data-test="apply-failure-details"]')).toBeTruthy();
    await vi.waitFor(() => expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(2));
  });

  it("shows partial apply details in the online upgrade dialog", async () => {
    adminApi.applyMarketDeploymentSource.mockRejectedValue(partialApplyError(true));
    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.upgradeOnline"));
    await vi.waitFor(() => expect(adminApi.preflightMarketDeploymentSource).toHaveBeenCalled());
    await clickButton(t("superAdmin.market.confirmUpgrade"));

    expectPartialApplyDetailsVisible(true);
    expect(document.querySelector(".market-upgrade-dialog [data-test='apply-failure-details']")).toBeTruthy();
    // 1 on mount + 1 on switching to the Installed tab + 1 after partial failure refresh.
    await vi.waitFor(() => expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(3));
  });

  it("keeps server-rechecked uninstall blockers visible after confirmation is refused", async () => {
    adminApi.uninstallMarketDeploymentInstallation.mockRejectedValue(new PlatformHttpError(
      "Uninstall blocked by current references",
      409,
      "MARKET_PREFLIGHT_BLOCKED",
      {
        installation,
        issues: [{
          code: "IN_USE",
          message: "Newly added panel still uses this package",
          reference: "Operations dashboard",
          resolution: "Remove the component from the panel first.",
        }],
        impacts: [],
      },
    ));
    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));
    expect(elementByButtonText(t("superAdmin.market.confirmUninstall")).disabled).toBe(false);

    await clickButton(t("superAdmin.market.confirmUninstall"));

    expect(document.body.textContent).toContain("Newly added panel still uses this package");
    expect(document.body.textContent).toContain("Operations dashboard");
    expect(document.body.textContent).toContain("Remove the component from the panel first.");
    expect(elementByButtonText(t("superAdmin.market.confirmUninstall")).disabled).toBe(true);
  });

  it("keeps uninstall blocker details when the server returns issues without impacts", async () => {
    adminApi.uninstallMarketDeploymentInstallation.mockRejectedValue(new PlatformHttpError(
      "Data adapter is in use",
      409,
      "OBJECT_IN_USE",
      {
        issues: [{
          code: "OBJECT_IN_USE",
          message: "A data source added after preflight still uses this adapter",
          reference: "Warehouse production",
          resolution: "Remove or reassign the data source before uninstalling.",
        }],
      },
    ));
    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));
    expect(elementByButtonText(t("superAdmin.market.confirmUninstall")).disabled).toBe(false);

    await clickButton(t("superAdmin.market.confirmUninstall"));

    expect(document.body.textContent).toContain("A data source added after preflight still uses this adapter");
    expect(document.body.textContent).toContain("Warehouse production");
    expect(document.body.textContent).toContain("Remove or reassign the data source before uninstalling.");
    expect(elementByButtonText(t("superAdmin.market.confirmUninstall")).disabled).toBe(true);
  });

  it("renders status-only HTTP failures through localized copy", async () => {
    adminApi.getMarketDeploymentSources.mockRejectedValue(
      new PlatformHttpError("", 502, null),
    );

    await mountPage();

    expect(ElMessage.error).toHaveBeenCalledWith(t("admin.requestFailedWithStatus", { status: 502 }));
  });

  it("matches runtime facts by plugin identity and shows a failed runtime without restart copy", async () => {
    const fact = runtimeFact({
      runtimeStatus: "failed",
      failureReason: "entry class failed to initialize",
      pendingStatus: "active",
      restartRequired: true,
    });
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([identityInstallation], [fact]),
    );

    await mountPage();
    await clickInstalledTab();

    const runtimeCell = document.querySelector('[data-test="runtime-fact-identity-plugin:campus-cas"]');
    const pendingCell = document.querySelector('[data-test="pending-fact-identity-plugin:campus-cas"]');
    expect(runtimeCell).toBeTruthy();
    expect(pendingCell).toBeTruthy();
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeStatusFailed"));
    expect(runtimeCell!.textContent).toContain("entry class failed to initialize");
    expect(runtimeCell!.textContent).toContain("campus-cas-1.0.0.jar");
    expect(runtimeCell!.textContent).toContain("sha256:live");
    expect(runtimeCell!.textContent).toContain("Declared API 1 · expected 1");
    expect(runtimeCell!.textContent).toContain("redirect");
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingStatusActive"));
    expect(pendingCell!.textContent).not.toContain(t("superAdmin.market.restartRequiredForService", { service: "data-engine" }));
  });

  it("shows loaded and on-disk versions separately for a pending replacement", async () => {
    const replacementMarketId = "example:data-adapter:columnar-connectors";
    const fact = runtimeFact({
      kind: "data-adapter",
      pluginId: "warehouse-connectors",
      instanceId: adapterInstanceId,
      loadedMarketId: adapterId,
      loadedVersion: "1.0.0",
      loadedChecksum: "sha256:old",
      jarName: "warehouse-connectors-1.0.0.jar",
      capabilities: undefined,
      adapterTypes: ["postgresql", "mysql"],
      pendingStatus: "pending_replace",
      diskMarketId: replacementMarketId,
      diskVersion: "1.1.0",
      diskChecksum: "sha256:new",
      restartRequired: true,
    });
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([adapterInstallation], [fact]),
    );

    await mountPage();
    await clickInstalledTab();

    const runtimeCell = document.querySelector(`[data-test="runtime-fact-${adapterInstanceId}"]`);
    const pendingCell = document.querySelector(`[data-test="pending-fact-${adapterInstanceId}"]`);
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeStatusLoaded"));
    expect(runtimeCell!.textContent).toContain("1.0.0");
    expect(runtimeCell!.textContent).toContain("postgresql");
    expect(runtimeCell!.textContent).toContain("mysql");
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeLoadedMarketId", { id: adapterId }));
    expect(runtimeCell!.textContent).not.toContain(replacementMarketId);
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingStatusPendingReplace"));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskMarketId", { id: replacementMarketId }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskVersion", { version: "1.1.0" }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskChecksum", { checksum: "sha256:new" }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.restartRequiredForService", { service: "data-engine" }));
  });

  it("keeps disk metadata in the pending column for a plugin enabled only after restart", async () => {
    const fact = runtimeFact({
      runtimeStatus: "not_found",
      nativeStatus: "NOT_FOUND",
      loadedMarketId: undefined,
      loadedVersion: undefined,
      loadedChecksum: undefined,
      jarName: "campus-cas-1.1.0.jar",
      capabilities: undefined,
      pendingStatus: "pending_enable",
      diskVersion: "1.1.0",
      diskChecksum: "sha256:pending",
      restartRequired: true,
    });
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([identityInstallation], [fact]),
    );

    await mountPage();
    await clickInstalledTab();

    const runtimeCell = document.querySelector('[data-test="runtime-fact-identity-plugin:campus-cas"]');
    const pendingCell = document.querySelector('[data-test="pending-fact-identity-plugin:campus-cas"]');
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeStatusNotFound"));
    expect(runtimeCell!.textContent).not.toContain("campus-cas-1.1.0.jar");
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingStatusPendingEnable"));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskVersion", { version: "1.1.0" }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskChecksum", { checksum: "sha256:pending" }));
    expect(pendingCell!.textContent).toContain("campus-cas-1.1.0.jar");
    expect(pendingCell!.textContent).toContain("Declared API 1 · expected 1");
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.restartRequiredForService", { service: "data-engine" }));
  });

  it("shows non-failed runtime diagnostics such as a missing plugin JAR", async () => {
    const fact = runtimeFact({
      runtimeStatus: "not_found",
      nativeStatus: "MISSING",
      loadedMarketId: undefined,
      loadedVersion: undefined,
      loadedChecksum: undefined,
      jarName: undefined,
      capabilities: undefined,
      failureReason: "No identity plugin JAR found in backend_data/identity-plugins/campus-cas",
      pendingStatus: "active",
      restartRequired: false,
    });
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([identityInstallation], [fact]),
    );

    await mountPage();
    await clickInstalledTab();

    const runtimeCell = document.querySelector('[data-test="runtime-fact-identity-plugin:campus-cas"]');
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeStatusNotFound"));
    expect(runtimeCell!.textContent).toContain("No identity plugin JAR found in backend_data/identity-plugins/campus-cas");
    expect(runtimeCell!.querySelector('[data-test="runtime-diagnostic"]')).toBeTruthy();
    expect(runtimeCell!.querySelector('[data-test="runtime-failure"]')).toBeNull();
  });

  it("keeps a post-uninstall pending removal remnant visible in the installed view", async () => {
    const fact = runtimeFact({
      pluginId: "retired-cas",
      loadedMarketId: "example:identity-plugin:retired-cas",
      loadedVersion: "0.9.0",
      jarName: "retired-cas-0.9.0.jar",
      pendingStatus: "pending_remove",
      diskPresent: false,
      diskMarketId: undefined,
      diskVersion: undefined,
      diskChecksum: undefined,
      restartRequired: true,
    });
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([], [fact]),
    );

    await mountPage();
    await clickInstalledTab();

    const remnant = document.querySelector('[data-test="pending-remove-list"]');
    expect(remnant).toBeTruthy();
    expect(remnant!.textContent).toContain("retired-cas");
    expect(remnant!.textContent).toContain(t("superAdmin.market.pendingRemoveTitle", { name: "retired-cas" }));
    expect(remnant!.textContent).toContain(t("superAdmin.market.pendingRemoveHint", { service: "data-engine" }));
    expect(remnant!.textContent).toContain(t("superAdmin.market.runtimeStatusLoaded"));
    expect(remnant!.textContent).toContain(t("superAdmin.market.pendingStatusPendingRemove"));
    expect(remnant!.textContent).toContain("0.9.0");
  });

  it("shows an honest unreadable runtime warning and marks Java plugin rows unreadable", async () => {
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([identityInstallation], [], {
        readable: false,
        error: "data-engine connection refused",
      }),
    );

    await mountPage();
    await clickInstalledTab();

    const warning = document.querySelector('[data-test="runtime-unreadable"]');
    expect(warning).toBeTruthy();
    expect(warning!.textContent).toContain(t("superAdmin.market.runtimeUnreadableTitle"));
    expect(warning!.textContent).toContain("data-engine connection refused");
    const table = document.querySelector(".market-installations-table");
    expect(table!.textContent).toContain(t("superAdmin.market.runtimeStatusUnavailable"));
    expect(table!.textContent).toContain(t("superAdmin.market.pendingStatusUnavailable"));
  });

  it("renders post-install restart, configuration, steps and verification guidance", async () => {
    const configSnippet = "identityPlugins:\n  campus-cas:\n    enabled: true";
    adminApi.applyMarketDeploymentSource.mockResolvedValue({
      completed: [{
        installation: { ...installation, version: "1.1.0" },
        restartRequired: true,
        guidance: {
          message: "Register the identity plugin before restarting",
          settingsPath: "Super Admin → Identity Plugins",
          targets: [],
          restartService: "data-engine",
          restartHint: "Restart data-engine after saving the YAML file.",
          configFile: "backend_data/identity-plugins.yaml",
          configSnippet,
          envVars: ["ONTOMATO_IDENTITY_PLUGINS_CONFIG", "CAS_CLIENT_ID"],
          steps: ["Register the plugin in YAML", "Restart data-engine", "Open Identity Plugins"],
          verifyPath: "/super-admin?section=identity-plugins",
        },
      }],
    });

    const wrapper = await mountPage();
    document.querySelector<HTMLElement>(".market-catalog-table .el-table__row")!.click();
    await flushPromises();
    await clickButton(t("superAdmin.market.install"));
    await clickButton(t("superAdmin.market.confirmInstall"));

    const guidance = document.querySelector('[data-test="post-install-guidance"]');
    expect(guidance).toBeTruthy();
    expect(guidance!.textContent).toContain("Register the identity plugin before restarting");
    expect(guidance!.textContent).toContain("data-engine");
    expect(guidance!.textContent).toContain("backend_data/identity-plugins.yaml");
    expect(guidance!.textContent).toContain("Restart data-engine after saving the YAML file.");
    expect(guidance!.textContent).toContain("ONTOMATO_IDENTITY_PLUGINS_CONFIG");
    expect(guidance!.textContent).toContain("CAS_CLIENT_ID");
    expect(guidance!.textContent).toContain("Register the plugin in YAML");
    expect(guidance!.textContent).toContain(configSnippet);
    expect(guidance!.querySelector('button[aria-label="Copy example configuration"]')).toBeTruthy();
    const verifyLink = wrapper.findComponent(RouterLink);
    expect(verifyLink.exists()).toBe(true);
    expect(verifyLink.props("to")).toBe("/super-admin?section=identity-plugins");
  });

  it("keeps domain-scoped verification guidance as readable text instead of a dead link", async () => {
    adminApi.applyMarketDeploymentSource.mockResolvedValue({
      completed: [{
        installation: { ...adapterInstallation, version: "2.1.0" },
        restartRequired: true,
        guidance: {
          message: "Restart before configuring the warehouse adapters",
          settingsPath: "Domain Settings → Data Sources",
          targets: [],
          restartService: "data-engine",
          restartHint: "Restart data-engine before adding a warehouse source.",
          steps: ["Restart data-engine", "Open Domain Settings → Data Sources"],
          verifyPath: "/settings/system-config/data-adapters",
        },
      }],
    });

    await mountPage();
    document.querySelector<HTMLElement>(".market-catalog-table .el-table__row")!.click();
    await flushPromises();
    await clickButton(t("superAdmin.market.install"));
    await clickButton(t("superAdmin.market.confirmInstall"));

    const guidance = document.querySelector('[data-test="post-install-guidance"]');
    expect(guidance).toBeTruthy();
    expect(guidance!.querySelector("a.guidance-verify-link")).toBeNull();
    expect(guidance!.querySelector("a")).toBeNull();
    expect(guidance!.textContent).toContain("Domain Settings → Data Sources");
    expect(guidance!.textContent).toContain(t("superAdmin.market.guidanceVerifyManual", { path: "/settings/system-config/data-adapters" }));
  });

  it("renders uninstall guidance after a confirmed uninstall", async () => {
    adminApi.uninstallMarketDeploymentInstallation.mockResolvedValue({
      instanceId,
      restartRequired: true,
      guidance: {
        message: "Remove the plugin registration before restarting",
        settingsPath: "Super Admin → Identity Plugins",
        targets: [],
        restartService: "data-engine",
        restartHint: "Restart data-engine to unload the plugin.",
        steps: ["Restart data-engine"],
        verifyPath: "/super-admin?section=identity-plugins",
      },
    });

    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));
    await clickButton(t("superAdmin.market.confirmUninstall"));

    const guidance = document.querySelector('[data-test="post-install-guidance"]');
    expect(guidance).toBeTruthy();
    expect(guidance!.textContent).toContain(t("superAdmin.market.uninstall"));
    expect(guidance!.textContent).toContain("Remove the plugin registration before restarting");
    expect(guidance!.textContent).toContain("Restart data-engine to unload the plugin.");
    expect(guidance!.querySelector<HTMLAnchorElement>("a.guidance-verify-link")?.getAttribute("href"))
      .toBe("/super-admin?section=identity-plugins");
  });

  it("replaces an older install guidance notice when the same plugin is uninstalled", async () => {
    const state = useIdentityInstallationState([pendingEnableIdentityFact()]);
    adminApi.preflightMarketDeploymentUninstall.mockResolvedValue({ installation: identityInstallation, issues: [], impacts: [] });
    adminApi.uninstallMarketDeploymentInstallation.mockResolvedValue({
      instanceId: identityInstanceId,
      restartRequired: true,
      guidance: javaPluginGuidance("Uninstall guidance for the same plugin"),
    });

    await mountPage();
    await performCatalogInstallWithGuidance("Install guidance for the same plugin");
    expect(document.body.textContent).toContain("Install guidance for the same plugin");

    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));
    state.setPlugins([pendingRemoveIdentityFact()]);
    state.setInstalled([]);
    await clickButton(t("superAdmin.market.confirmUninstall"));

    expect(document.body.textContent).toContain("Uninstall guidance for the same plugin");
    expect(document.body.textContent).not.toContain("Install guidance for the same plugin");
    expect(document.querySelectorAll(".market-guidance-alert")).toHaveLength(1);
  });

  it("clears an install restart notice after a refresh shows the plugin active", async () => {
    const state = useIdentityInstallationState([pendingEnableIdentityFact()]);
    await mountPage();
    await performCatalogInstallWithGuidance("Install guidance cleared after activation");
    expect(document.body.textContent).toContain("Install guidance cleared after activation");

    state.setPlugins([runtimeFact({ instanceId: identityInstanceId })]);
    await clickRefreshAction();

    expect(document.body.textContent).not.toContain("Install guidance cleared after activation");
    expect(document.querySelector('[data-test="post-install-guidance"]')).toBeNull();
  });

  it("keeps an install restart notice while runtime facts remain unreadable", async () => {
    const state = useIdentityInstallationState([pendingEnableIdentityFact()]);
    await mountPage();
    await performCatalogInstallWithGuidance("Install guidance kept while unreadable");
    expect(document.body.textContent).toContain("Install guidance kept while unreadable");

    state.setPlugins([]);
    state.setRuntimeOverrides({ readable: false, error: "data-engine runtime unavailable" });
    await clickRefreshAction();

    expect(document.body.textContent).toContain("Install guidance kept while unreadable");
  });

  it("clears an install restart notice after a refresh shows the plugin failed without pending changes", async () => {
    const state = useIdentityInstallationState([pendingEnableIdentityFact()]);
    await mountPage();
    await performCatalogInstallWithGuidance("Install guidance cleared after failure");
    expect(document.body.textContent).toContain("Install guidance cleared after failure");

    state.setPlugins([runtimeFact({
      instanceId: identityInstanceId,
      runtimeStatus: "failed",
      failureReason: "entry class failed to initialize",
      pendingStatus: "active",
      restartRequired: false,
    })]);
    await clickRefreshAction();

    expect(document.body.textContent).not.toContain("Install guidance cleared after failure");
    expect(document.querySelector('[data-test="post-install-guidance"]')).toBeNull();
  });

  it("clears an uninstall restart notice after the pending removal fact disappears", async () => {
    const state = useIdentityInstallationState([pendingEnableIdentityFact()]);
    adminApi.preflightMarketDeploymentUninstall.mockResolvedValue({ installation: identityInstallation, issues: [], impacts: [] });
    adminApi.uninstallMarketDeploymentInstallation.mockResolvedValue({
      instanceId: identityInstanceId,
      restartRequired: true,
      guidance: javaPluginGuidance("Uninstall guidance cleared after restart"),
    });

    await mountPage();
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));
    state.setPlugins([pendingRemoveIdentityFact()]);
    state.setInstalled([]);
    await clickButton(t("superAdmin.market.confirmUninstall"));
    expect(document.body.textContent).toContain("Uninstall guidance cleared after restart");

    state.setPlugins([]);
    await clickRefreshAction();

    expect(document.body.textContent).not.toContain("Uninstall guidance cleared after restart");
    expect(document.querySelector('[data-test="post-install-guidance"]')).toBeNull();
  });

  it("resolves disk-synthesized and legacy plugin product kinds including execution-engine-adapter", () => {
    expect(installedJavaPluginId({
      ...identityInstallation,
      products: [{ kind: "identity-plugin", id: "campus-cas", version: "1.0.0", ownership: "installed" }],
    } as never)).toBe("campus-cas");
    expect(installedJavaPluginId({
      ...identityInstallation,
      products: [{ kind: "IDENTITY_PLUGIN", id: "campus-cas", version: "1.0.0", ownership: "installed" }],
    } as never)).toBe("campus-cas");
    expect(installedJavaPluginId({
      ...adapterInstallation,
      products: [{ kind: "DATA_ADAPTER_TYPE", id: "dm", version: "1.0.0", ownership: "installed" }],
    } as never)).toBe("dm");
    expect(formatProduct({ kind: "identity-plugin", id: "campus-cas", version: "1.0.0", ownership: "installed" })).toBe("identity-plugin:campus-cas");
    expect(formatProduct({ kind: "DATA_ADAPTER_TYPE", id: "dm", version: "1.0.0", ownership: "installed" })).toBe("data-adapter:dm");
    expect(formatProduct({ kind: "execution-engine-adapter", id: "spark-sql", version: "1.0.0", ownership: "installed" })).toBe("execution-engine-adapter:spark-sql");
  });

  it("renders execution engine two-column runtime, architectures, and agent-runtime restart copy", async () => {
    const engineInstanceId = "00000000-4000-8000-8000-000000000005";
    const engineInstallation = {
      ...installation,
      instanceId: engineInstanceId,
      id: "example:execution-engine-adapter:spark-agent",
      title: "Spark Agent",
      version: "2.0.0",
      products: [{ kind: "execution-engine-adapter", id: "spark-agent", version: "2.0.0", ownership: "installed" }],
    };
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload(
        [engineInstallation],
        [{
          kind: "execution-engine-adapter",
          pluginId: "spark-agent",
          displayName: "Spark Agent",
          instanceId: engineInstanceId,
          runtimeStatus: "loaded",
          loadedMarketId: "example:execution-engine-adapter:spark-agent",
          loadedVersion: "1.0.0",
          loadedChecksum: "sha256:old-engine",
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          architectures: ["amd64"],
          runtimeArchitecture: "amd64",
          pendingStatus: "pending_replace",
          diskPresent: true,
          diskMarketId: "example:execution-engine-adapter:spark-agent",
          diskVersion: "2.0.0",
          diskChecksum: "sha256:new-engine",
          diskDeclaredApiVersion: "1",
          diskArchitectures: ["amd64", "arm64"],
          restartRequired: true,
          restartService: "agent-runtime",
        }],
        { executionEngineReadable: true, runtimeArchitecture: "amd64" },
      ),
    );

    await mountPage();
    await clickInstalledTab();

    const runtimeCell = document.querySelector(`[data-test="runtime-fact-${engineInstanceId}"]`);
    const pendingCell = document.querySelector(`[data-test="pending-fact-${engineInstanceId}"]`);
    expect(runtimeCell).toBeTruthy();
    expect(pendingCell).toBeTruthy();
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeStatusLoaded"));
    expect(runtimeCell!.textContent).toContain("1.0.0");
    expect(runtimeCell!.textContent).toContain("amd64");
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeHostArchitecture", { arch: "amd64" }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingStatusPendingReplace"));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskVersion", { version: "2.0.0" }));
    expect(pendingCell!.textContent).toContain("arm64");
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.restartRequiredForService", { service: "agent-runtime" }));
  });

  it("shows executionEngineReadable: false independently without obscuring Java plugins", async () => {
    const engineInstanceId = "00000000-4000-8000-8000-000000000006";
    const engineInstallation = {
      ...installation,
      instanceId: engineInstanceId,
      id: "example:execution-engine-adapter:spark-agent",
      title: "Spark Agent",
      version: "1.0.0",
      products: [{ kind: "execution-engine-adapter", id: "spark-agent", version: "1.0.0", ownership: "installed" }],
    };
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload(
        [identityInstallation, engineInstallation],
        [runtimeFact({ instanceId: identityInstanceId })],
        {
          readable: true,
          executionEngineReadable: false,
          executionEngineError: "agent-runtime connection refused",
        },
      ),
    );

    await mountPage();
    await clickInstalledTab();

    expect(document.querySelector('[data-test="runtime-unreadable"]')).toBeNull();
    const engineWarning = document.querySelector('[data-test="execution-engine-runtime-unreadable"]');
    expect(engineWarning).toBeTruthy();
    expect(engineWarning!.textContent).toContain(t("superAdmin.market.executionEngineRuntimeUnreadableTitle"));
    expect(engineWarning!.textContent).toContain("agent-runtime connection refused");
    const javaCell = document.querySelector(`[data-test="runtime-fact-${identityInstanceId}"]`);
    expect(javaCell!.textContent).toContain(t("superAdmin.market.runtimeStatusLoaded"));
    const table = document.querySelector(".market-installations-table");
    expect(table!.textContent).toContain(t("superAdmin.market.runtimeStatusUnavailable"));
  });

  it("renders a pending_remove card for an execution engine pointing to agent-runtime", async () => {
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload(
        [],
        [{
          kind: "execution-engine-adapter",
          pluginId: "retired-engine",
          displayName: "Retired Engine",
          runtimeStatus: "loaded",
          loadedMarketId: "example:execution-engine-adapter:retired-engine",
          loadedVersion: "1.2.0",
          expectedApiVersion: 1,
          pendingStatus: "pending_remove",
          diskPresent: false,
          restartRequired: true,
          restartService: "agent-runtime",
        }],
        { executionEngineReadable: true },
      ),
    );

    await mountPage();
    await clickInstalledTab();

    const remnant = document.querySelector('[data-test="pending-remove-list"]');
    expect(remnant).toBeTruthy();
    expect(remnant!.textContent).toContain(t("superAdmin.market.pendingRemoveTitle", { name: "retired-engine" }));
    expect(remnant!.textContent).toContain("Retired Engine");
    expect(remnant!.textContent).toContain(t("superAdmin.market.pendingRemoveHint", { service: "agent-runtime" }));
    expect(remnant!.textContent).toContain(t("superAdmin.market.kindExecutionEngineAdapter"));
  });

  it("reconciles execution engine restart guidance against executionEngineReadable and preserves immediate-remove notices", async () => {
    const engineInstanceId = "00000000-4000-8000-8000-000000000007";
    const engineInstallation = {
      ...installation,
      instanceId: engineInstanceId,
      id: "example:execution-engine-adapter:spark-agent",
      title: "Spark Agent",
      version: "1.0.0",
      products: [{ kind: "execution-engine-adapter", id: "spark-agent", version: "1.0.0", ownership: "installed" }],
    };
    let plugins: unknown[] = [{
      kind: "execution-engine-adapter",
      pluginId: "spark-agent",
      instanceId: engineInstanceId,
      runtimeStatus: "not_found",
      expectedApiVersion: 1,
      pendingStatus: "pending_enable",
      diskPresent: true,
      diskVersion: "1.0.0",
      diskDeclaredApiVersion: "1",
      diskArchitectures: ["amd64"],
      restartRequired: true,
      restartService: "agent-runtime",
    }];
    let installed: unknown[] = [engineInstallation];
    adminApi.getMarketDeploymentInstallations.mockImplementation(async () => installationsPayload(
      installed,
      plugins,
      { executionEngineReadable: true },
    ));
    adminApi.applyMarketDeploymentSource.mockResolvedValue({
      completed: [{
        installation: engineInstallation,
        restartRequired: true,
        guidance: {
          message: "Restart agent-runtime to enable Spark Agent",
          settingsPath: "Agent Builder → open the target agent → Model → Execution Engine",
          targets: [],
          restartService: "agent-runtime",
          restartHint: "Restart agent-runtime for the execution engine plugin to take effect.",
          steps: [
            "Restart agent-runtime",
            "Select Spark Agent under Agent Builder → open the target agent → Model → Execution Engine",
          ],
        },
      }],
    });

    await mountPage();
    document.querySelector<HTMLElement>(".market-catalog-table .el-table__row")!.click();
    await flushPromises();
    await clickButton(t("superAdmin.market.install"));
    await clickButton(t("superAdmin.market.confirmInstall"));
    expect(document.body.textContent).toContain("Restart agent-runtime to enable Spark Agent");

    // Once agent-runtime restarts and reports active, the restart notice clears automatically
    plugins = [{
      kind: "execution-engine-adapter",
      pluginId: "spark-agent",
      instanceId: engineInstanceId,
      runtimeStatus: "loaded",
      loadedVersion: "1.0.0",
      declaredApiVersion: "1",
      expectedApiVersion: 1,
      pendingStatus: "active",
      diskPresent: true,
      restartRequired: false,
      restartService: "agent-runtime",
    }];
    await clickRefreshAction();
    expect(document.querySelector('[data-test="post-install-guidance"]')).toBeNull();

    // Uninstalling a staged-only engine with restartRequired: false keeps its informational notice visible
    adminApi.preflightMarketDeploymentUninstall.mockResolvedValue({ installation: engineInstallation, issues: [], impacts: [] });
    adminApi.uninstallMarketDeploymentInstallation.mockResolvedValue({
      instanceId: engineInstanceId,
      restartRequired: false,
      guidance: {
        message: "Removed immediately with no agent-runtime restart required",
        settingsPath: "Agent Builder → open the target agent → Model → Execution Engine",
        targets: [],
      },
    });
    await clickInstalledTab();
    await clickButton(t("superAdmin.market.uninstall"));
    plugins = [];
    installed = [];
    await clickButton(t("superAdmin.market.confirmUninstall"));
    expect(document.body.textContent).toContain("Removed immediately with no agent-runtime restart required");
  });

  it("renders placeholder acquisition for disk-synthesized plugins and omits loaded version on failed execution engine rows", async () => {
    const failedEngineInstanceId = "00000000-4000-8000-8000-000000000008";
    const { acquisition: _omitted, ...diskEngineBase } = installation;
    const diskEngineInstallation = {
      ...diskEngineBase,
      instanceId: failedEngineInstanceId,
      id: "example:execution-engine-adapter:broken-engine",
      title: "Broken Engine",
      version: "1.4.0",
      products: [{ kind: "execution-engine-adapter", id: "broken-engine", version: "1.4.0", ownership: "installed" }],
    };
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload(
        [diskEngineInstallation],
        [{
          kind: "execution-engine-adapter",
          pluginId: "broken-engine",
          displayName: "Broken Engine",
          instanceId: failedEngineInstanceId,
          runtimeStatus: "failed",
          failureReason: "installed() check must return boolean true",
          expectedApiVersion: 1,
          pendingStatus: "active",
          diskPresent: true,
          diskMarketId: "example:execution-engine-adapter:broken-engine",
          diskVersion: "1.4.0",
          diskChecksum: "sha256:disk-attempt",
          diskProblem: "Corrupted adapter declaration",
          restartRequired: false,
          restartService: "agent-runtime",
        }],
        { executionEngineReadable: true },
      ),
    );

    await mountPage();
    await clickInstalledTab();

    // Omitted acquisition renders placeholder `—` instead of fabricating "Catalog"
    const placeholder = document.querySelector('[data-test="acquisition-placeholder"]');
    expect(placeholder?.textContent).toBe("—");
    const table = document.querySelector(".market-installations-table");
    expect(table!.textContent).not.toContain(t("superAdmin.market.acquisitionCatalog"));

    // Failed execution engine runtime cell shows Failed + failureReason and NO loaded version/checksum
    const runtimeCell = document.querySelector(`[data-test="runtime-fact-${failedEngineInstanceId}"]`);
    const pendingCell = document.querySelector(`[data-test="pending-fact-${failedEngineInstanceId}"]`);
    expect(runtimeCell!.textContent).toContain(t("superAdmin.market.runtimeStatusFailed"));
    expect(runtimeCell!.textContent).toContain("installed() check must return boolean true");
    expect(runtimeCell!.textContent).not.toContain("1.4.0");
    expect(runtimeCell!.textContent).not.toContain("sha256:disk-attempt");

    // Attempted version/checksum and diskProblem are displayed in the disk/pending column
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskMarketId", { id: "example:execution-engine-adapter:broken-engine" }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskVersion", { version: "1.4.0" }));
    expect(pendingCell!.textContent).toContain(t("superAdmin.market.pendingDiskChecksum", { checksum: "sha256:disk-attempt" }));
    expect(pendingCell!.querySelector('[data-test="disk-problem"]')?.textContent).toContain("Corrupted adapter declaration");
  });

  it("renders installation-less corrupt or failed runtime facts in dedicated diagnostic cards alongside pending_remove", async () => {
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload(
        [],
        [
          {
            kind: "execution-engine-adapter",
            pluginId: "retiring-engine",
            displayName: "Retiring Engine",
            runtimeStatus: "loaded",
            loadedMarketId: "example:execution-engine-adapter:retiring-engine",
            loadedVersion: "1.0.0",
            expectedApiVersion: 1,
            pendingStatus: "pending_remove",
            diskPresent: false,
            restartRequired: true,
            restartService: "agent-runtime",
          },
          {
            kind: "execution-engine-adapter",
            pluginId: "corrupt-loaded-engine",
            displayName: "Corrupt Loaded Engine",
            runtimeStatus: "loaded",
            loadedMarketId: "example:execution-engine-adapter:corrupt-loaded-engine",
            loadedVersion: "2.1.0",
            expectedApiVersion: 1,
            pendingStatus: null,
            diskPresent: false,
            diskProblem: "Engine plugin slot file is corrupt",
            restartRequired: false,
            restartService: "agent-runtime",
          },
          {
            kind: "execution-engine-adapter",
            pluginId: "failed-orphan-engine",
            displayName: "Failed Orphan Engine",
            runtimeStatus: "failed",
            failureReason: "Missing ontoplato-market.json at startup",
            expectedApiVersion: 1,
            pendingStatus: "active",
            diskPresent: true,
            diskProblem: "Invalid or missing ontoplato-market.json",
            restartRequired: false,
            restartService: "agent-runtime",
          },
        ],
        { executionEngineReadable: true },
      ),
    );

    await mountPage();
    await clickInstalledTab();

    // Normal pending_remove stays in the warning pending-remove list
    const pendingRemoveList = document.querySelector('[data-test="pending-remove-list"]');
    expect(pendingRemoveList).toBeTruthy();
    expect(pendingRemoveList!.textContent).toContain("retiring-engine");
    expect(pendingRemoveList!.textContent).not.toContain("corrupt-loaded-engine");
    expect(pendingRemoveList!.textContent).not.toContain("failed-orphan-engine");

    // Installation-less corrupt/failed runtime facts render clearly in orphan-runtime-diagnostics
    const diagnostics = document.querySelector('[data-test="orphan-runtime-diagnostics"]');
    expect(diagnostics).toBeTruthy();
    expect(diagnostics!.textContent).toContain(t("superAdmin.market.orphanRuntimeDiagnosticTitle", { name: "corrupt-loaded-engine" }));
    expect(diagnostics!.textContent).toContain(t("superAdmin.market.runtimeStatusLoaded"));
    expect(diagnostics!.textContent).toContain("2.1.0");
    expect(diagnostics!.textContent).toContain("Engine plugin slot file is corrupt");
    expect(diagnostics!.textContent).toContain(t("superAdmin.market.orphanRuntimeDiagnosticTitle", { name: "failed-orphan-engine" }));
    expect(diagnostics!.textContent).toContain(t("superAdmin.market.runtimeStatusFailed"));
    expect(diagnostics!.textContent).toContain("Missing ontoplato-market.json at startup");
    expect(diagnostics!.textContent).toContain("Invalid or missing ontoplato-market.json");
  });

  it("shows explicit inspecting and preflight loading text in the file install dialog", async () => {
    let resolveInspect!: (value: unknown) => void;
    let resolvePreflight!: (value: unknown) => void;
    adminApi.inspectMarketDeploymentPackages.mockImplementation(() => new Promise(resolve => { resolveInspect = resolve; }));
    adminApi.preflightMarketDeploymentFiles.mockImplementation(() => new Promise(resolve => { resolvePreflight = resolve; }));

    await mountPage();
    document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.click();
    await flushPromises();

    const input = document.querySelector<HTMLInputElement>(".market-file-dialog input[type='file']");
    const zip = new File([new Uint8Array([1, 2, 3])], "charts.zip", { type: "application/zip" });
    setInputFiles(input!, [zip]);
    await flushPromises();

    const inspectLoading = document.querySelector('[data-test="preflight-loading"]');
    expect(inspectLoading).toBeTruthy();
    expect(inspectLoading!.textContent).toContain(t("superAdmin.market.inspectingPackages"));

    resolveInspect({
      packages: [{ id: packageId, version: "1.1.0", kind: "component-package", title: "Charts", description: "Reusable charts" }],
      root: { id: packageId, version: "1.1.0" },
    });
    await flushPromises();

    const preflightLoading = document.querySelector('[data-test="preflight-loading"]');
    expect(preflightLoading).toBeTruthy();
    expect(preflightLoading!.textContent).toContain(t("superAdmin.market.preflightRunning"));

    resolvePreflight([planStep("1.1.0")]);
    await flushPromises();

    expect(document.querySelector('[data-test="preflight-loading"]')).toBeNull();
    expect(document.body.textContent).toContain(t("superAdmin.market.preflightSteps"));
  });

  it("keeps installed tab actions enabled while a slow remote catalog request is still pending", async () => {
    adminApi.getMarketDeploymentCatalog.mockImplementation(() => new Promise(() => {}));
    adminApi.getMarketDeploymentInstallations.mockResolvedValue(
      installationsPayload([identityInstallation], [runtimeFact({ instanceId: identityInstanceId })]),
    );

    await mountPage();
    await clickInstalledTab();

    expect(document.body.textContent).toContain("CAS sign-in");
    expect(elementByButtonText(t("superAdmin.market.upgradeOnline")).disabled).toBe(false);
    expect(elementByButtonText(t("superAdmin.market.upgradeFromFile")).disabled).toBe(false);
    expect(elementByButtonText(t("superAdmin.market.uninstall")).disabled).toBe(false);
    expect(document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.disabled).toBe(false);
  });

  it("shows unreadable empty state on startup outage instead of no-packages copy and reloads when switching to installed tab", async () => {
    let available = false;
    adminApi.getMarketDeploymentInstallations.mockImplementation(async () => (
      available
        ? installationsPayload([identityInstallation], [runtimeFact({ instanceId: identityInstanceId })])
        : {
          canRead: true,
          canChange: false,
          scope: { kind: "deployment" },
          installations: null,
          firstPublicationOptions: null,
          pluginRuntime: { readable: false, error: "data-engine restarting", plugins: [] },
        }
    ));

    await mountPage();
    await clickInstalledTab();

    const table = document.querySelector(".market-installations-table");
    expect(table!.textContent).toContain(t("superAdmin.market.installationsUnreadableEmpty"));
    expect(table!.textContent).not.toContain(t("superAdmin.market.installationsEmpty"));
    expect(document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.disabled).toBe(true);

    // Once data-engine recovers, switching to the Installed tab reloads immediately and renders real rows.
    available = true;
    const installableTab = Array.from(document.querySelectorAll<HTMLElement>(".el-tabs__item"))
      .find(tab => tab.textContent?.trim() === t("superAdmin.market.installable"));
    installableTab!.click();
    await flushPromises();
    await clickInstalledTab();

    expect(document.querySelector('[data-test="runtime-unreadable"]')).toBeNull();
    expect(table!.textContent).toContain("CAS sign-in");
    expect(document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.disabled).toBe(false);
    expect(elementByButtonText(t("superAdmin.market.uninstall")).disabled).toBe(false);
  });

  it("automatically recovers installed plugins after a startup transient without manual refresh", async () => {
    vi.useFakeTimers();
    try {
      let recovered = false;
      adminApi.getMarketDeploymentInstallations.mockImplementation(async () => (
        recovered
          ? installationsPayload([identityInstallation], [runtimeFact({ instanceId: identityInstanceId })])
          : {
            canRead: true,
            canChange: false,
            scope: { kind: "deployment" },
            installations: null,
            firstPublicationOptions: null,
            pluginRuntime: { readable: false, error: "data-engine starting", plugins: [] },
          }
      ));

      await mountPage();
      await clickInstalledTab();

      const table = document.querySelector(".market-installations-table");
      expect(table!.textContent).toContain(t("superAdmin.market.installationsUnreadableEmpty"));
      expect(document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.disabled).toBe(true);

      recovered = true;
      await vi.advanceTimersByTimeAsync(2000);
      await flushPromises();

      expect(table!.textContent).toContain("CAS sign-in");
      expect(document.querySelector('[data-test="runtime-unreadable"]')).toBeNull();
      expect(document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!.disabled).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("enables Install from file from sources canChange without waiting on slow installations loading", async () => {
    let resolveInstallations!: (value: unknown) => void;
    adminApi.getMarketDeploymentSources.mockResolvedValue({
      publicConfigured: true,
      privateConfigured: false,
      platformVersion: "5.1.0-dev.1",
      platformCoreVersion: "5.1.0",
      canChange: true,
    });
    adminApi.getMarketDeploymentInstallations.mockImplementation(() => new Promise(resolve => {
      resolveInstallations = resolve;
    }));

    await mountPage();

    // Even while /installations is still pending (e.g., slow agent-runtime), Install from file is immediately enabled.
    const installFromFileBtn = document.querySelector<HTMLButtonElement>(".test-action-market-file-install")!;
    expect(installFromFileBtn.disabled).toBe(false);

    // If /installations later resolves with degraded canChange: false (e.g., data-engine outage), the button disables.
    resolveInstallations({
      canRead: true,
      canChange: false,
      scope: { kind: "deployment" },
      installations: null,
      firstPublicationOptions: null,
      pluginRuntime: { readable: false, error: "data-engine unavailable", plugins: [] },
    });
    await flushPromises();
    expect(installFromFileBtn.disabled).toBe(true);
  });

  it("does not schedule background retries when an in-flight degraded installations response settles after unmount", async () => {
    vi.useFakeTimers();
    try {
      let resolveInstallations!: (value: unknown) => void;
      adminApi.getMarketDeploymentInstallations.mockImplementation(() => new Promise(resolve => {
        resolveInstallations = resolve;
      }));

      const wrapper = await mountPage();
      expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(1);

      // Unmount while the initial installations request is still in flight.
      wrapper.unmount();

      // Resolve with a degraded response after unmount; stale serial must ignore it and arm no retry timer.
      resolveInstallations({
        canRead: true,
        canChange: false,
        scope: { kind: "deployment" },
        installations: null,
        firstPublicationOptions: null,
        pluginRuntime: { readable: false, error: "data-engine restarting", plugins: [] },
      });
      await flushPromises();

      await vi.advanceTimersByTimeAsync(15_000);
      await flushPromises();
      expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

});
