import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp } from "vue";
import { ElMessage } from "element-plus";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { confirmDanger } from "@ontomato/platform-shell";
import ApiKeysDialog from "../ApiKeysDialog.vue";
import { openApiKeysDialog } from "../open-api-keys-dialog";
import { platformAdminGlobal, platformAdminI18n } from "../../__tests__/harness";
import type { CreatedApiKey, OwnApiKey, PlatformApi } from "../../api";

vi.mock("element-plus", async (original) => ({
  ...(await original<object>()),
  ElMessage: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
}));
vi.mock("@ontomato/foundation-ui/clipboard", () => ({ copyText: vi.fn() }));
vi.mock("@ontomato/platform-shell", async (original) => ({
  ...(await original<object>()),
  confirmDanger: vi.fn(),
}));

const i18n = platformAdminI18n();
const t = i18n.global.t;

const ci: OwnApiKey = { id: "k1", name: "CI pipeline", createdAt: Date.UTC(2026, 11, 1, 8), lastUsedAt: null };
const mcp: OwnApiKey = { id: "k2", name: "MCP client", createdAt: Date.UTC(2026, 10, 3, 8), lastUsedAt: Date.UTC(2026, 11, 8, 9) };

function stubApi(keys: OwnApiKey[]) {
  const listed = [...keys];
  return {
    listOwnApiKeys: vi.fn(async () => [...listed]),
    createOwnApiKey: vi.fn(async (name: string): Promise<CreatedApiKey> => {
      const key = { id: "k3", name, createdAt: Date.UTC(2026, 11, 9, 8), lastUsedAt: null };
      listed.unshift(key);
      return { ...key, apiKey: "ak_plaintext-shown-once" };
    }),
    deleteOwnApiKey: vi.fn(async (id: string) => {
      listed.splice(listed.findIndex((key) => key.id === id), 1);
      return { success: true, data: true };
    }),
  } satisfies Partial<PlatformApi>;
}

const wrappers: ReturnType<typeof mount>[] = [];
afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  vi.clearAllMocks();
  document.body.innerHTML = "";
});

async function open(api: Partial<PlatformApi>) {
  const wrapper = mount(ApiKeysDialog, { attachTo: document.body, global: platformAdminGlobal(api, { i18n }) });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

function body() {
  return document.body.textContent ?? "";
}

function button(text: string) {
  return [...document.body.querySelectorAll<HTMLButtonElement>("button")].find((item) => item.textContent?.trim() === text)!;
}

describe("ApiKeysDialog", () => {
  it("lists the member's own keys with when each was created and last used", async () => {
    const api = stubApi([ci, mcp]);
    await open(api);
    expect(api.listOwnApiKeys).toHaveBeenCalledTimes(1);
    const rows = [...document.body.querySelectorAll(".api-keys-row")];
    expect(rows.map((row) => row.querySelector(".api-keys-row-name")?.textContent)).toEqual(["CI pipeline", "MCP client"]);
    expect(rows[0]?.textContent).toContain(t("apiKeys.neverUsed"));
    expect(rows[1]?.textContent).not.toContain(t("apiKeys.neverUsed"));
    expect(body()).toContain(t("apiKeys.intro"));
  });

  it("says so when the member has no key", async () => {
    await open(stubApi([]));
    expect(body()).toContain(t("apiKeys.empty"));
  });

  it("shows why the list did not load and reads it again on retry", async () => {
    const api = stubApi([ci]);
    api.listOwnApiKeys.mockRejectedValueOnce(new Error("service down"));
    await open(api);
    expect(body()).toContain(t("apiKeys.loadFailed"));
    expect(body()).toContain("service down");
    button(t("common.retry")).click();
    await flushPromises();
    expect(api.listOwnApiKeys).toHaveBeenCalledTimes(2);
    expect(body()).toContain("CI pipeline");
  });

  it("creates a named key and shows its plaintext once, then not again", async () => {
    const api = stubApi([ci]);
    const wrapper = await open(api);
    button(t("apiKeys.new")).click();
    await flushPromises();
    expect(button(t("apiKeys.create")).disabled).toBe(true);
    await wrapper.findComponent({ name: "ElInput" }).setValue("  Nightly export  ");
    document.body.querySelector<HTMLFormElement>(".api-keys-naming")!.dispatchEvent(new Event("submit"));
    await flushPromises();

    expect(api.createOwnApiKey).toHaveBeenCalledWith("Nightly export");
    expect(document.body.querySelector(".api-keys-secret-value")?.textContent).toBe("ak_plaintext-shown-once");
    expect(body()).toContain(t("apiKeys.shownOnce"));
    // The list is read again from the service, not patched locally.
    expect(api.listOwnApiKeys).toHaveBeenCalledTimes(2);
    expect(document.body.querySelector(".api-keys-row-name")?.textContent).toBe("Nightly export");

    vi.mocked(copyText).mockResolvedValueOnce(true);
    button(t("common.copy")).click();
    await flushPromises();
    expect(copyText).toHaveBeenCalledWith("ak_plaintext-shown-once");
    expect(ElMessage.success).toHaveBeenCalledWith(t("common.copiedToClipboard"));

    button(t("apiKeys.done")).click();
    await flushPromises();
    expect(body()).not.toContain("ak_plaintext-shown-once");
  });

  it("asks to copy by hand when copying fails", async () => {
    const api = stubApi([]);
    const wrapper = await open(api);
    button(t("apiKeys.new")).click();
    await flushPromises();
    await wrapper.findComponent({ name: "ElInput" }).setValue("CLI");
    document.body.querySelector<HTMLFormElement>(".api-keys-naming")!.dispatchEvent(new Event("submit"));
    await flushPromises();
    vi.mocked(copyText).mockResolvedValueOnce(false);
    button(t("common.copy")).click();
    await flushPromises();
    expect(ElMessage.warning).toHaveBeenCalledWith(t("common.copyFailedManual"));
    expect(ElMessage.success).not.toHaveBeenCalled();
  });

  it("reports why a key could not be created and keeps the name for another try", async () => {
    const api = stubApi([]);
    api.createOwnApiKey.mockRejectedValueOnce(new Error("forbidden"));
    const wrapper = await open(api);
    button(t("apiKeys.new")).click();
    await flushPromises();
    await wrapper.findComponent({ name: "ElInput" }).setValue("CLI");
    document.body.querySelector<HTMLFormElement>(".api-keys-naming")!.dispatchEvent(new Event("submit"));
    await flushPromises();
    expect(ElMessage.error).toHaveBeenCalledWith(expect.stringContaining("forbidden"));
    expect(document.body.querySelector(".api-keys-secret-value")).toBeNull();
    expect(document.body.querySelector(".api-keys-naming")).not.toBeNull();
  });

  it("deletes a key only after the danger confirmation", async () => {
    const api = stubApi([ci, mcp]);
    await open(api);
    const deleteMcp = () =>
      document.body.querySelector<HTMLButtonElement>(`button[aria-label="${t("common.delete")} MCP client"]`)!.click();

    vi.mocked(confirmDanger).mockResolvedValueOnce(false);
    deleteMcp();
    await flushPromises();
    expect(api.deleteOwnApiKey).not.toHaveBeenCalled();

    vi.mocked(confirmDanger).mockResolvedValueOnce(true);
    deleteMcp();
    await flushPromises();
    expect(confirmDanger).toHaveBeenLastCalledWith(
      t("apiKeys.deleteConfirm", { name: "MCP client" }),
      t("apiKeys.deleteTitle"),
      expect.anything(),
    );
    expect(api.deleteOwnApiKey).toHaveBeenCalledWith("k2");
    expect(ElMessage.success).toHaveBeenCalledWith(t("apiKeys.deleted"));
    expect([...document.body.querySelectorAll(".api-keys-row-name")].map((item) => item.textContent)).toEqual(["CI pipeline"]);
  });
});

describe("openApiKeysDialog", () => {
  it("opens the dialog over the page with the app's text and platform host", async () => {
    const api = stubApi([mcp]);
    const global = platformAdminGlobal(api, { i18n });
    const app = createApp({ render: () => null });
    for (const plugin of global.plugins) app.use(plugin);
    for (const key of Reflect.ownKeys(global.provide)) {
      app.provide(key as symbol, (global.provide as Record<symbol, unknown>)[key as symbol]);
    }
    openApiKeysDialog(app);
    await flushPromises();
    expect(body()).toContain(t("apiKeys.title"));
    expect(document.body.querySelector(".api-keys-row-name")?.textContent).toBe("MCP client");
  });
});
