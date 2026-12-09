import { afterEach, describe, expect, it } from "vitest";
import { createApp, h, nextTick, type App } from "vue";
import { AppMenu } from "..";

let app: App | null = null;
afterEach(() => {
  app?.unmount();
  app = null;
  document.body.innerHTML = "";
});

describe("AppMenu inside a custom frame", () => {
  // Custom application frames place <app-menu> in an ordinary block column with no fixed height. The menu column is a
  // vertical flex container, so its height comes from the flex basis of the page list: a zero basis collapses the list
  // and hides every entry. happy-dom computes the component's real styles but not layout, so the test checks that
  // basis together with the entries' own visibility.
  it("keeps the page list sized by its entries in a block container without a fixed height", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    app = createApp({
      render: () =>
        h("div", { class: "custom-frame-column" }, [
          h(AppMenu, {
            title: "Catalog",
            groups: [{ key: "pages", items: [{ id: "/courses", label: "Courses" }, { id: "/enrollments", label: "Enrollments" }] }],
            activeId: "/courses",
          }),
        ]),
    });
    app.mount(host);
    await nextTick();

    const menu = host.querySelector<HTMLElement>(".platform-app-menu")!;
    const pages = menu.querySelector<HTMLElement>(".app-menu-pages")!;
    expect(getComputedStyle(menu).flexDirection).toBe("column");
    expect(getComputedStyle(pages).display).toBe("flex");
    expect(getComputedStyle(pages).flexBasis).toBe("auto");

    const rows = Array.from(pages.querySelectorAll<HTMLElement>(".page-row"));
    expect(rows.map((row) => row.textContent?.trim())).toEqual(["Courses", "Enrollments"]);
    for (const row of rows) {
      expect(getComputedStyle(row).display).not.toBe("none");
      expect(getComputedStyle(row).visibility).not.toBe("hidden");
    }
  });
});
