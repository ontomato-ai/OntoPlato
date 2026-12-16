import { defineComponent, h } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import { providePageActions } from "@ontomato/platform-shell";
import SuperAdminMarket from "../SuperAdminMarket.vue";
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
  getMarketDeploymentAdoptable: vi.fn(),
  preflightMarketDeploymentAdopt: vi.fn(),
  applyMarketDeploymentAdopt: vi.fn(),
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
  const item = id === pluginId ? pluginItem : componentItem;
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
  const wrapper = mount(MarketHarness, {
    attachTo: document.body,
    global: platformAdminGlobal(adminApi, { i18n }),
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
  adminApi.getMarketDeploymentCatalogVersions.mockImplementation(async (_source: string, id: string) => ({
    entry: { id, kind: id === pluginId ? "identity-plugin" : "component-package", maintainer: { name: "Example" } },
    versions: [
      { ...entryFor(id).release, version: "1.1.0", recommended: true },
      { ...entryFor(id).release, version: "1.0.0", recommended: false },
    ],
  }));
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
  adminApi.getMarketDeploymentAdoptable.mockResolvedValue({
    assets: [{ kind: "component-package", assetId: "@example/charts", label: "Local charts", version: "1.0.0", members: ["alpha"] }],
  });
  adminApi.preflightMarketDeploymentAdopt.mockResolvedValue({
    ok: true,
    asset: { kind: "component-package", assetId: "@example/charts", label: "Local charts", version: "1.0.0" },
    artifact: { id: packageId, version: "1.1.0", kind: "component-package", title: "Charts", description: "" },
    issues: [],
    impacts: [],
  });
  adminApi.applyMarketDeploymentAdopt.mockResolvedValue({ installation });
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

async function chooseAdoptCoordinate(labelPart: string): Promise<void> {
  document.querySelector<HTMLElement>(".adopt-form .el-select")!.click();
  await flushPromises();
  const option = [...document.querySelectorAll<HTMLElement>(".el-select-dropdown__item")]
    .find(item => item.textContent?.includes(labelPart));
  expect(option).toBeTruthy();
  option!.click();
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
    await vi.waitFor(() => expect(adminApi.getMarketDeploymentInstallations).toHaveBeenCalledTimes(2));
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

  it("renders status-only HTTP failures through localized copy", async () => {
    adminApi.getMarketDeploymentSources.mockRejectedValue(
      new PlatformHttpError("", 502, null),
    );

    await mountPage();

    expect(ElMessage.error).toHaveBeenCalledWith(t("admin.requestFailedWithStatus", { status: 502 }));
  });

  it("adopts a local component package after catalog-entry verification", async () => {
    await mountPage();
    document.querySelector<HTMLButtonElement>(".test-action-market-adopt")!.click();
    await flushPromises();
    expect(adminApi.getMarketDeploymentAdoptable).toHaveBeenCalledOnce();

    document.querySelector<HTMLElement>(".adopt-asset-table .el-table__row")!.click();
    await flushPromises();
    await chooseAdoptCoordinate("Charts 1.1.0");

    await clickButton(t("superAdmin.market.verifyAdoption"));
    expect(adminApi.preflightMarketDeploymentAdopt).toHaveBeenCalledWith({
      kind: "component-package",
      assetId: "@example/charts",
      source: { source: "public", id: packageId, version: "1.1.0" },
    }, undefined);
    await clickButton(t("superAdmin.market.confirmAdopt"));
    expect(adminApi.applyMarketDeploymentAdopt).toHaveBeenCalledWith({
      kind: "component-package",
      assetId: "@example/charts",
      source: { source: "public", id: packageId, version: "1.1.0" },
    }, undefined);
  });

  it("ignores a stale adoption verification after the catalog coordinate changes", async () => {
    let resolvePreflight: ((value: unknown) => void) | undefined;
    adminApi.preflightMarketDeploymentAdopt.mockImplementationOnce(() => new Promise(resolve => {
      resolvePreflight = resolve;
    }));
    await mountPage();
    document.querySelector<HTMLButtonElement>(".test-action-market-adopt")!.click();
    await flushPromises();
    document.querySelector<HTMLElement>(".adopt-asset-table .el-table__row")!.click();
    await flushPromises();
    await chooseAdoptCoordinate("Charts 1.1.0");

    await clickButton(t("superAdmin.market.verifyAdoption"));
    await chooseAdoptCoordinate("Charts 1.0.0");
    resolvePreflight?.({
      ok: true,
      asset: { kind: "component-package", assetId: "@example/charts", label: "Local charts", version: "1.0.0" },
      artifact: { id: packageId, version: "1.1.0", kind: "component-package", title: "Charts", description: "" },
      issues: [],
      impacts: [],
    });
    await flushPromises();

    expect(elementByButtonText(t("superAdmin.market.confirmAdopt")).disabled).toBe(true);
    expect(adminApi.applyMarketDeploymentAdopt).not.toHaveBeenCalled();
  });

  it("adopts a local component package after uploaded ZIP verification", async () => {
    await mountPage();
    document.querySelector<HTMLButtonElement>(".test-action-market-adopt")!.click();
    await flushPromises();
    document.querySelector<HTMLElement>(".adopt-asset-table .el-table__row")!.click();
    await flushPromises();

    const fileMode = [...document.querySelectorAll<HTMLElement>(".adopt-form .el-radio-button")]
      .find(item => item.textContent?.trim() === t("superAdmin.market.verifyFromFile"));
    expect(fileMode).toBeTruthy();
    fileMode!.click();
    await flushPromises();
    const input = document.querySelector<HTMLInputElement>(".market-adopt-dialog input[type='file']");
    expect(input).toBeTruthy();
    const zip = new File([new Uint8Array([1])], "local-charts.zip", { type: "application/zip" });
    setInputFiles(input!, [zip]);
    await flushPromises();

    await clickButton(t("superAdmin.market.verifyAdoption"));
    expect(adminApi.preflightMarketDeploymentAdopt).toHaveBeenCalledWith({
      kind: "component-package",
      assetId: "@example/charts",
    }, zip);
    await clickButton(t("superAdmin.market.confirmAdopt"));
    expect(adminApi.applyMarketDeploymentAdopt).toHaveBeenCalledWith({
      kind: "component-package",
      assetId: "@example/charts",
    }, zip);
  });
});
