import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import { describe, expect, it } from "vitest";
import ProductApplicationIdentity from "../edition/ProductApplicationIdentity.vue";

describe("product application identity", () => {
  it("keeps the catalog label separate and updates when the owning application changes", async () => {
    const i18n = createI18n({ legacy: false, locale: "zh-CN", messages: {} });
    const application = { id: "episteme", label: "Knowledge workspace", icon: "book-open", prefix: "/episteme", category: "business" as const };
    const workspace = document.createElement("div");
    workspace.className = "platform-app-body";
    workspace.innerHTML = '<header><span data-application-identity-host="page"></span><h1>Current task</h1><button>Page action</button></header><div id="identity-mount"></div>';
    document.body.append(workspace);
    const wrapper = mount(ProductApplicationIdentity, { attachTo: workspace.querySelector("#identity-mount")!, props: { application }, global: { plugins: [i18n] } });
    await flushPromises();
    const badge = () => workspace.querySelector<HTMLElement>(".product-application-identity")!;
    expect(badge().parentElement?.hasAttribute("data-application-identity-host")).toBe(true);
    expect(workspace.querySelector("h1")!.textContent).toBe("Current task");
    expect(badge().querySelector(".product-identity-chinese")!.textContent!.length).toBeGreaterThan(0);
    const firstName = badge().querySelector(".product-identity-english")!.textContent;

    const menu = document.createElement("aside");
    menu.innerHTML = '<h2><span data-application-identity-host="menu"></span><span>Application menu</span></h2>';
    workspace.append(menu);
    await flushPromises();
    expect(menu.contains(badge())).toBe(true);
    expect(workspace.querySelectorAll(".product-application-identity")).toHaveLength(1);
    expect(workspace.querySelector("header button")!.textContent).toBe("Page action");
    menu.remove();
    await flushPromises();
    expect(workspace.querySelector("header")!.contains(badge())).toBe(true);

    await wrapper.setProps({ application: { ...application, id: "app-builder", label: "Build tools" } });
    await flushPromises();
    expect(badge().querySelector(".product-identity-english")!.textContent).not.toBe(firstName);
    const replacement = document.createElement("span");
    replacement.setAttribute("data-application-identity-host", "page");
    workspace.querySelector("[data-application-identity-host]")!.replaceWith(replacement);
    await flushPromises();
    expect(badge().parentElement).toBe(replacement);
    i18n.global.locale.value = "en";
    await wrapper.vm.$nextTick();
    expect(Boolean(badge().querySelector(".product-identity-chinese"))).toBe(false);
    expect(badge().querySelector(".product-identity-english")!.getAttribute("lang")).toBe("en");

    await wrapper.setProps({ application: { ...application, id: "custom-business-app" } });
    expect(Boolean(workspace.querySelector(".product-application-identity"))).toBe(false);
    wrapper.unmount();
    workspace.remove();
  });
});
