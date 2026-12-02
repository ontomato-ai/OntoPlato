import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SuperAdminTabAppearance from "../SuperAdminTabAppearance.vue";
import { platformAdminGlobal, platformAdminI18n } from "../../__tests__/harness";
import { resetSiteTabAppearanceStateForTest } from "../../site-appearance";

const i18n = platformAdminI18n();
const t = i18n.global.t;
const api = {
  getSiteAppearance: vi.fn(async () => ({ title: "旧标题", favicon: "" })),
  saveSiteAppearance: vi.fn(async (value: { title: string; favicon: string }) => ({ ...value })),
};
const wrappers: ReturnType<typeof mount>[] = [];

async function mountPage() {
  const base = platformAdminGlobal(api, { i18n });
  const wrapper = mount(SuperAdminTabAppearance, { global: base });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}
const button = (wrapper: ReturnType<typeof mount>, text: string) =>
  wrapper.findAll("button").find((candidate) => candidate.text() === text)!;

describe("super admin tab appearance", () => {
  beforeEach(() => {
    resetSiteTabAppearanceStateForTest();
    document.head.innerHTML = '<link rel="icon" type="image/svg+xml" href="./ontoplato-mark.svg" />';
    document.title = "OntoPlato";
    api.getSiteAppearance.mockReset().mockResolvedValue({ title: "旧标题", favicon: "" });
    api.saveSiteAppearance.mockClear().mockImplementation(async value => ({ ...value }));
  });

  afterEach(() => {
    wrappers.splice(0).forEach(wrapper => wrapper.unmount());
    resetSiteTabAppearanceStateForTest();
  });

  it("saves the edited title, applies it immediately, and can restore defaults before saving", async () => {
    const wrapper = await mountPage();
    const input = wrapper.find<HTMLInputElement>("input.el-input__inner");
    expect(input.element.value).toBe("旧标题");
    expect(wrapper.find(".browser-tab-title").text()).toBe("旧标题");

    await input.setValue("新平台标题");
    await button(wrapper, t("common.save")).trigger("click");
    await flushPromises();
    expect(api.saveSiteAppearance).toHaveBeenCalledWith({ title: "新平台标题", favicon: "" });
    expect(document.title).toBe("新平台标题");

    await button(wrapper, t("superAdmin.tabAppearanceReset")).trigger("click");
    expect(api.saveSiteAppearance).toHaveBeenCalledTimes(1);
    expect(input.element.value).toBe("");
    expect(wrapper.find(".browser-tab-title").text()).toBe("OntoPlato");
  });

  it("hides the form after a read failure so it cannot overwrite the stored value, then retries", async () => {
    api.getSiteAppearance.mockReset()
      .mockRejectedValueOnce(new Error("failed"))
      .mockResolvedValueOnce({ title: "已配置标题", favicon: "" });
    const wrapper = await mountPage();

    expect(wrapper.find("input.el-input__inner").exists()).toBe(false);
    expect(wrapper.text()).toContain(t("superAdmin.tabAppearanceLoadFailed"));

    await button(wrapper, t("common.retry")).trigger("click");
    await flushPromises();
    expect(wrapper.find<HTMLInputElement>("input.el-input__inner").element.value).toBe("已配置标题");
  });
});
