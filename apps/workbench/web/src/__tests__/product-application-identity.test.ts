import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import { describe, expect, it } from "vitest";
import ProductApplicationIdentity from "../edition/ProductApplicationIdentity.vue";

describe("product application identity", () => {
  it("avoids duplicate working headings while following cached pages and mobile menus", async () => {
    const workspace = document.createElement("div");
    workspace.className = "platform-app-body";
    workspace.innerHTML = `
      <style>.identity-test-hidden { display: none; }</style>
      <aside id="menu"><span data-application-identity-host="menu"></span></aside>
      <section id="catalog"><span data-application-identity-host="page"></span></section>
      <section id="detail" hidden><span data-application-identity-host="detail"></span><h1>Record</h1><button>Back</button></section>
      <header id="compact" hidden><span data-application-identity-host="compact"></span></header>
      <aside id="drawer" hidden><div id="drawer-heading" hidden><span data-application-identity-host="compact-menu"></span></div></aside>
      <div id="identity-mount"></div>`;
    document.body.append(workspace);
    const wrapper = mount(ProductApplicationIdentity, {
      attachTo: workspace.querySelector("#identity-mount")!,
      props: { application: { id: "agents", label: "Agent platform", icon: "bot", prefix: "/agents", openAddress: "/agents", category: "business" as const } },
      global: { plugins: [createI18n({ legacy: false, locale: "zh-CN", messages: {} })] },
    });
    const element = (id: string) => workspace.querySelector<HTMLElement>(`#${id}`)!;
    const hasIdentity = (id: string) => !!element(id).querySelector(".product-application-identity");
    try {
      await flushPromises();
      expect(hasIdentity("menu")).toBe(true);
      expect(hasIdentity("catalog")).toBe(false);
      expect(element("menu").querySelector(".product-identity-chinese")?.textContent).toBe("稷下");
      expect(element("menu").querySelector(".product-identity-english")?.textContent).toBe("Stoa");
      element("catalog").hidden = true;
      element("detail").hidden = false;
      await flushPromises();
      expect(hasIdentity("catalog")).toBe(false);
      expect(hasIdentity("detail")).toBe(false);
      expect(element("detail").querySelector("h1")?.textContent).toBe("Record");
      expect(element("detail").querySelector("button")?.textContent).toBe("Back");

      element("menu").hidden = true;
      element("compact").hidden = false;
      await flushPromises();
      expect(hasIdentity("compact")).toBe(true);
      element("drawer").hidden = false;
      element("drawer-heading").hidden = false;
      await flushPromises();
      expect(hasIdentity("compact")).toBe(false);
      expect(hasIdentity("drawer-heading")).toBe(true);
      element("drawer").className = "identity-test-hidden";
      await flushPromises();
      expect(hasIdentity("compact")).toBe(true);
      expect(hasIdentity("detail")).toBe(false);
      expect(workspace.querySelectorAll(".product-application-identity")).toHaveLength(1);
      element("compact").hidden = true;
      await flushPromises();
      expect(hasIdentity("detail")).toBe(true);
    } finally {
      wrapper.unmount();
      workspace.remove();
    }
  });

  it("preserves bilingual names across locales and replaces content hosts without changing page controls", async () => {
    const i18n = createI18n({ legacy: false, locale: "zh-CN", messages: {} });
    const application = { id: "permissions", label: "Permissions", icon: "book-open", prefix: "/permissions", openAddress: "/permissions", category: "business" as const };
    const workspace = document.createElement("div");
    workspace.className = "platform-app-body";
    workspace.innerHTML = '<aside><span data-application-identity-host="menu"></span></aside><header><span data-application-identity-host="welcome"></span><h1>Current task</h1><button>Page action</button></header><div id="identity-mount"></div>';
    document.body.append(workspace);
    const wrapper = mount(ProductApplicationIdentity, { attachTo: workspace.querySelector("#identity-mount")!, props: { application }, global: { plugins: [i18n] } });
    const badge = () => workspace.querySelector<HTMLElement>("header .product-application-identity")!;
    try {
      await flushPromises();
      expect(workspace.querySelector("h1")!.textContent).toBe("Current task");
      expect(badge().querySelector(".product-identity-chinese")!.textContent!.length).toBeGreaterThan(0);
      expect(badge().querySelector(".product-identity-english")!.getAttribute("lang")).toBe("en");
      expect(workspace.querySelector("aside .product-identity-caption")!.textContent).toBe(application.label);
      const firstName = badge().querySelector(".product-identity-chinese")!.textContent;
      await wrapper.setProps({ application: { ...application, id: "app-builder", label: "Build tools" } });
      await flushPromises();
      expect(badge().querySelector(".product-identity-chinese")!.textContent).not.toBe(firstName);
      for (const locale of ["zh-TW", "en"]) {
        i18n.global.locale.value = locale;
        await wrapper.vm.$nextTick();
        expect(badge().querySelector(".product-identity-chinese")).not.toBeNull();
        expect(badge().querySelector(".product-identity-english")).not.toBeNull();
      }
      const replacement = document.createElement("span");
      replacement.setAttribute("data-application-identity-host", "page");
      workspace.querySelector("aside")!.hidden = true;
      workspace.querySelector('header [data-application-identity-host]')!.replaceWith(replacement);
      await flushPromises();
      expect(badge().parentElement).toBe(replacement);
      expect(workspace.querySelector("header button")!.textContent).toBe("Page action");
      await wrapper.setProps({ application: { ...application, id: "custom-business-app" } });
      expect(workspace.querySelector(".product-application-identity")).toBeNull();
    } finally {
      wrapper.unmount();
      workspace.remove();
    }
  });
  it("shows Episteme content branding only in the new inquiry welcome", async () => {
    const workspace = document.createElement("div");
    workspace.className = "platform-app-body";
    workspace.innerHTML = '<aside><span data-application-identity-host="menu"></span></aside><header><span data-application-identity-host="page"></span><h1>Documents</h1></header><section hidden><span data-application-identity-host="welcome"></span></section><div id="identity-mount"></div>';
    document.body.append(workspace);
    const wrapper = mount(ProductApplicationIdentity, {
      attachTo: workspace.querySelector("#identity-mount")!,
      props: { application: { id: "episteme", label: "Knowledge workspace", icon: "book-open", prefix: "/episteme", openAddress: "/episteme", category: "business" as const } },
      global: { plugins: [createI18n({ legacy: false, locale: "zh-CN", messages: {} })] },
    });
    try {
      await flushPromises();
      expect(workspace.querySelector("aside .product-application-identity")).not.toBeNull();
      expect(workspace.querySelector("header .product-application-identity")).toBeNull();
      expect(workspace.querySelector("h1")?.textContent).toBe("Documents");
      const welcome = workspace.querySelector("section")!;
      welcome.hidden = false;
      await flushPromises();
      expect(welcome.querySelector(".product-application-identity")).not.toBeNull();
      welcome.hidden = true;
      workspace.querySelector("header span")!.setAttribute("data-application-identity-host", "conversation");
      await flushPromises();
      expect(workspace.querySelectorAll(".product-application-identity")).toHaveLength(1);
    } finally {
      wrapper.unmount();
      workspace.remove();
    }
  });

});
