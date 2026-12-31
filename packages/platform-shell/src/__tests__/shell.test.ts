import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, type App } from "vue";
import { PlatformShell, PlatformRail, PlatformAccountMenu, AppMenu, AppPanelPages } from "..";
import type { PlatformAccount, PlatformApp, PlatformPreferences, PlatformShellLabels } from "../types";

const labels: PlatformShellLabels = {
  expandRail: "Expand applications",
  collapseRail: "Collapse applications",
  applications: "Applications",
  brand: "Ontomato",
  account: "Account",
  language: "Language",
  theme: { light: "Light", dark: "Dark" },
  apiKeys: "API keys",
  signOut: "Sign out",
  opensInNewTab: "Opens in a new tab",
  openStandalone: "Open standalone",
  pages: "Pages",
  save: "Save",
  discard: "Discard",
  unsavedChanges: "Unsaved changes",
  more: "More",
};

/** The product rail in display order: the ontology applications, the business ones, the platform's own settings. */
const apps: PlatformApp[] = [
  { id: "ontology", label: "Ontology manager", icon: "ontology", rail: "top" },
  { id: "objects", label: "Object browser", icon: "objects", rail: "top" },
  { id: "agents", label: "Agent Platform", icon: "agents" },
  { id: "diagnosis", label: "Quality diagnosis", icon: "diagnosis" },
  { id: "knowledge", label: "Knowledge governance", icon: "knowledge" },
  { id: "dashboards", label: "Dashboards", icon: "pages" },
  { id: "schedule", label: "Scheduled tasks", icon: "schedule" },
  { id: "governance", label: "Data governance platform", icon: "governance", href: "https://example.test/governance" },
  { id: "permissions", label: "Permissions", icon: "permissions", rail: "bottom" },
  { id: "settings", label: "System settings", icon: "settings", rail: "bottom" },
];

/** The same rail without the permission centre and external application. */
const reducedApps: PlatformApp[] = apps.filter((app) => app.id !== "permissions" && app.id !== "governance");

function preferences(overrides: Partial<PlatformPreferences> = {}): PlatformPreferences {
  return {
    locales: ["en"],
    locale: "en",
    setLocale: vi.fn(),
    theme: "light",
    setTheme: vi.fn(),
    ...overrides,
  };
}

const account: PlatformAccount = { userName: "Ada", signOut: vi.fn() };

let app: App | null = null;
afterEach(() => {
  app?.unmount();
  app = null;
  document.body.innerHTML = "";
  localStorage.clear();
});

async function mount(component: unknown, props: Record<string, unknown>, slots: Record<string, (...args: never[]) => unknown> = {}) {
  const root = document.createElement("div");
  document.body.appendChild(root);
  app = createApp({ render: () => h(component as never, props, slots) });
  app.mount(root);
  await nextTick();
  return root;
}

describe("platform rail", () => {
  it.each([false, true])("identifies published builder applications when collapsed is %s", async (collapsed) => {
    const root = await mount(PlatformRail, {
      apps: [...apps, { id: "app-sales", label: "Sales", icon: "pages", rail: "apps", built: true, href: "#/applications/app-sales" }],
      activeAppId: "app-sales", account, preferences: preferences(), labels, collapsed,
    });
    const row = root.querySelector<HTMLAnchorElement>('a[aria-label="Sales · App Builder · Opens in a new tab"]')!;
    expect(row.getAttribute("aria-current")).toBe("page");
    expect(row.target).toBe("_blank");
    expect(row.relList.contains("noopener")).toBe(true);
    expect(row.querySelector(".rail-built-icon")).not.toBeNull();
    expect(row.querySelector(".rail-label")?.textContent?.trim()).toBe("Sales");
    expect(row.querySelector(".rail-label")?.getAttribute("aria-hidden")).toBe(collapsed ? "true" : null);
  });
  it("keeps the platform's own applications at the foot above the account and opens the external one in a new tab", async () => {
    const root = await mount(PlatformRail, { apps, activeAppId: "agents", account, preferences: preferences(), labels, collapsed: false });
    // The platform's own applications sit at the foot, above the account and outside the scrolling area.
    const foot = root.querySelector(".rail-foot")!;
    const accountRow = root.querySelector(".rail-account")!;
    expect(foot).not.toBeNull();
    expect(root.querySelector(".rail-scroll .rail-foot")).toBeNull();
    expect(foot.compareDocumentPosition(accountRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The external application is a link to another product and opens in a new tab; nothing selects it.
    const external = root.querySelector<HTMLAnchorElement>(".rail-row.external");
    expect(external?.getAttribute("target")).toBe("_blank");
    expect(external?.getAttribute("rel")).toContain("noopener");
    expect(external?.classList.contains("active")).toBe(false);
  });

  it("shows a direct standalone open button only when expanded and enabled, keeping row clicks inside the platform", async () => {
    const onSelect = vi.fn();
    const standaloneApps: PlatformApp[] = [
      { id: "agents", label: "Agent Platform", icon: "agents", rail: "top", standaloneHref: "https://example.test/#/agents/chat?standalone=1" },
      { id: "ontology", label: "Ontology manager", icon: "ontology", rail: "apps" },
      { id: "settings", label: "System settings", icon: "settings", rail: "bottom", standaloneHref: "https://example.test/#/settings?standalone=1" },
    ];
    const expanded = await mount(PlatformRail, {
      apps: standaloneApps,
      activeAppId: "agents",
      account,
      preferences: preferences(),
      labels,
      collapsed: false,
      onSelectApp: onSelect,
    });
    const links = [...expanded.querySelectorAll<HTMLAnchorElement>("a.rail-standalone")];
    expect(links.map(link => link.getAttribute("href"))).toEqual([
      "https://example.test/#/agents/chat?standalone=1",
      "https://example.test/#/settings?standalone=1",
    ]);
    for (const link of links) {
      expect(link.target).toBe("_blank");
      expect(link.relList.contains("noopener")).toBe(true);
    }
    // Clicking the application row itself still selects inside the platform.
    expanded.querySelector<HTMLButtonElement>(".rail-row.active")?.click();
    expect(onSelect).toHaveBeenCalledWith("agents");

    app?.unmount();
    const collapsed = await mount(PlatformRail, {
      apps: standaloneApps,
      activeAppId: "agents",
      account,
      preferences: preferences(),
      labels,
      collapsed: true,
    });
    expect(collapsed.querySelectorAll("a.rail-standalone")).toHaveLength(0);
  });

  it("gives each row at most two hover actions with pin only on temporary and personal rows", async () => {
    const onPin = vi.fn();
    const onUnpin = vi.fn();
    const onSelect = vi.fn();
    const actionApps: PlatformApp[] = [
      { id: "temp", label: "Temporary", icon: "pages", rail: "applications", temporary: true, standaloneHref: "https://example.test/#/temp?standalone=1" },
      { id: "mine", label: "Mine", icon: "pages", rail: "applications", personal: true, standaloneHref: "https://example.test/#/mine?standalone=1" },
      { id: "domain", label: "Domain default", icon: "pages", rail: "applications", standaloneHref: "https://example.test/#/domain?standalone=1" },
      { id: "plain", label: "Plain", icon: "pages", rail: "applications" },
      { id: "external", label: "External mine", icon: "pages", rail: "applications", personal: true, href: "https://external.example.test/" },
    ];
    const root = await mount(PlatformRail, {
      apps: actionApps,
      activeAppId: "temp",
      account,
      preferences: preferences(),
      labels: { ...labels, pinToRail: "Pin to sidebar", unpinFromRail: "Unpin (also removes from favorites)" },
      collapsed: false,
      onPin,
      onUnpin,
      onSelectApp: onSelect,
    });
    const item = (id: string) => root.querySelector<HTMLElement>(`li[data-app-id="${id}"]`)!;

    for (const id of ["temp", "mine", "domain", "plain", "external"]) {
      expect(item(id).querySelectorAll(".rail-action").length).toBeLessThanOrEqual(2);
    }
    const temporaryPin = item("temp").querySelector<HTMLButtonElement>(".rail-pin")!;
    expect(temporaryPin.getAttribute("aria-label")).toBe("Temporary · Pin to sidebar");
    expect(item("temp").querySelector(".rail-unpin")).toBeNull();
    expect(item("temp").querySelector(".rail-standalone")).not.toBeNull();
    expect(item("temp").querySelector(".rail-temporary-dot")).not.toBeNull();
    expect(item("temp").querySelector(".rail-item")!.classList.contains("action-count-2")).toBe(true);

    const personalUnpin = item("mine").querySelector<HTMLButtonElement>(".rail-unpin")!;
    expect(personalUnpin.getAttribute("aria-label")).toBe("Mine · Unpin (also removes from favorites)");
    expect(personalUnpin.querySelector("svg")?.getAttribute("fill")).toBe("currentColor");
    expect(item("mine").querySelector(".rail-standalone")).not.toBeNull();
    expect(item("mine").querySelector(".rail-temporary-dot")).toBeNull();

    expect(item("domain").querySelector(".rail-pin")).toBeNull();
    expect(item("domain").querySelector(".rail-standalone")).not.toBeNull();
    expect(item("domain").querySelector(".rail-item")!.classList.contains("action-count-1")).toBe(true);
    expect(item("plain").querySelector(".rail-actions")).toBeNull();
    expect(item("external").querySelector(".rail-row.external")).not.toBeNull();
    expect(item("external").querySelector(".rail-external")).not.toBeNull();
    expect(item("external").querySelector(".rail-unpin")).not.toBeNull();

    temporaryPin.click();
    personalUnpin.click();
    expect(onPin).toHaveBeenCalledWith("temp");
    expect(onUnpin).toHaveBeenCalledWith("mine");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("shows no row actions while the rail is collapsed", async () => {
    const root = await mount(PlatformRail, {
      apps: [
        { id: "temp", label: "Temporary", icon: "pages", rail: "applications", temporary: true, standaloneHref: "https://example.test/#/temp?standalone=1" },
        { id: "mine", label: "Mine", icon: "pages", rail: "applications", personal: true, standaloneHref: "https://example.test/#/mine?standalone=1" },
      ],
      activeAppId: "temp",
      account,
      preferences: preferences(),
      labels,
      collapsed: true,
    });
    expect(root.querySelectorAll(".rail-action")).toHaveLength(0);
  });

  it("draws no external application when the edition has none", async () => {
    const root = await mount(PlatformRail, { apps: reducedApps, activeAppId: "agents", account, preferences: preferences(), labels, collapsed: false });
    expect(root.querySelector(".rail-row.external")).toBeNull();
  });

  it("opens an external application whose address the host resolves, as a button, without selecting it", async () => {
    const open = vi.fn();
    const onSelect = vi.fn();
    const withSigned = [...apps, { id: "governance-sso", label: "Governance (signed jump)", icon: "governance", open }];
    const root = await mount(PlatformRail, {
      apps: withSigned,
      activeAppId: "agents",
      account,
      preferences: preferences(),
      labels,
      collapsed: false,
      onSelectApp: onSelect,
    });
    const row = [...root.querySelectorAll<HTMLElement>(".rail-row.external")].find((node) =>
      node.textContent?.includes("Governance (signed jump)"),
    );
    // A target the host must sign first is a button: the host opens the tab when it has the address.
    expect(row?.tagName).toBe("BUTTON");
    row?.click();
    expect(open).toHaveBeenCalledTimes(1);
    // An external application is never the current application.
    expect(onSelect).not.toHaveBeenCalled();
    expect(row?.classList.contains("active")).toBe(false);
  });

  it("marks the current application with the rail's selected band", async () => {
    const root = await mount(PlatformRail, { apps, activeAppId: "ontology", account, preferences: preferences(), labels, collapsed: false });
    const active = [...root.querySelectorAll(".rail-row.active")];
    expect(active).toHaveLength(1);
    expect(active[0].textContent).toContain("Ontology manager");
    expect(active[0].getAttribute("aria-current")).toBe("page");
  });

  it("shows an application declared but not built as disabled rather than hiding it", async () => {
    const withPending: PlatformApp[] = [
      ...apps,
      { id: "builder", label: "App builder", icon: "builder", unavailableHint: "Coming soon" },
    ];
    const root = await mount(PlatformRail, { apps: withPending, activeAppId: null, account, preferences: preferences(), labels, collapsed: false });
    const pending = root.querySelector(".rail-row.unavailable");
    expect(pending).not.toBeNull();
    expect(pending?.getAttribute("aria-disabled")).toBe("true");
    expect(pending?.getAttribute("data-tooltip")).toBe("Coming soon");
  });

  /*
   * Collapsed — the default — keeps the brand mark and application icons on one stationary axis while hiding labels
   * visually and from assistive tech until the rail slides open, keeping accessible row names and full-name tooltips.
   */
  it("collapses to stationary icons with brand mark, keeping accessible names and full-name tooltips", async () => {
    const expanded = await mount(PlatformRail, { apps, activeAppId: "agents", account, preferences: preferences(), labels, collapsed: false });
    expect(expanded.querySelectorAll(".rail-label")).toHaveLength(apps.length);
    expect([...expanded.querySelectorAll(".rail-label")].every((el) => el.getAttribute("aria-hidden") === null)).toBe(true);
    expect(expanded.querySelector(".brand-name")?.textContent).toBe("Ontomato");
    expect(expanded.querySelector(".rail-brand .rail-mark, .brand-mark")).not.toBeNull();
    expect(expanded.querySelector(".rail-toggle")?.getAttribute("aria-label")).toBe(labels.collapseRail);
    // The tooltip measures the label before showing an expanded row’s name.
    [...expanded.querySelectorAll<HTMLElement>(".rail-row")].forEach((row, index) => {
      expect(row.getAttribute("data-tooltip")).toBe(apps[index].label);
      expect(row.getAttribute("data-tooltip-overflow")).toBe(".rail-label");
    });
    app?.unmount();

    const collapsedRoot = await mount(PlatformRail, { apps, activeAppId: "agents", account, preferences: preferences(), labels, collapsed: true });
    // Labels stay mounted (aria-hidden) for smooth slide-out; brand mark stays stationary at the top.
    const collapsedLabels = [...collapsedRoot.querySelectorAll(".rail-label")];
    expect(collapsedLabels).toHaveLength(apps.length);
    expect(collapsedLabels.every((el) => el.getAttribute("aria-hidden") === "true")).toBe(true);
    expect(collapsedRoot.querySelector(".brand-name")?.getAttribute("aria-hidden")).toBe("true");
    expect(collapsedRoot.querySelector(".rail-brand-mark .brand-mark, .rail-brand-mark .brand-logo")).not.toBeNull();
    expect(collapsedRoot.querySelector(".rail-toggle")?.getAttribute("aria-label")).toBe(labels.expandRail);
    const rows = [...collapsedRoot.querySelectorAll<HTMLElement>(".rail-row")];
    expect(rows).toHaveLength(apps.length);
    rows.forEach((row, index) => {
      expect(row.getAttribute("aria-label")).toBe(apps[index].label);
      expect(row.getAttribute("data-tooltip")).toBe(apps[index].label);
    });
  });

  it("reports the selected application and the collapse toggle", async () => {
    const onSelect = vi.fn();
    const onCollapse = vi.fn();
    const root = await mount(PlatformRail, {
      apps,
      activeAppId: "agents",
      account,
      preferences: preferences(),
      labels,
      collapsed: false,
      onSelectApp: onSelect,
      "onUpdate:collapsed": onCollapse,
    });
    const target = [...root.querySelectorAll<HTMLButtonElement>("button.rail-row")].find((b) =>
      b.textContent?.includes("Object browser"),
    );
    target?.click();
    expect(onSelect).toHaveBeenCalledWith("objects");
    root.querySelector<HTMLButtonElement>(".rail-toggle")?.click();
    expect(onCollapse).toHaveBeenCalledWith(true);
  });

  it("folds a section's personal rows beyond 5 after its default rows, always displays the active one, and remembers expand state per user", async () => {
    const builtApps: PlatformApp[] = Array.from({ length: 7 }, (_, i) => ({
      id: `built-${i + 1}`,
      label: `App ${i + 1}`,
      icon: "pages",
      rail: "applications",
      personal: true,
    }));
    const railApps: PlatformApp[] = [
      { id: "agent-builder", label: "Agent Builder", icon: "agent-builder", rail: "applications" },
      { id: "app-builder", label: "App Builder", icon: "builder", rail: "applications" },
      ...builtApps,
    ];

    // Default folded: shows both builders + first 5 registered apps + More toggle with hidden count 2.
    const root = await mount(PlatformRail, {
      apps: railApps,
      activeAppId: "built-1",
      account,
      preferences: preferences(),
      labels: { ...labels, collapse: "Collapse" },
      collapsed: false,
    });
    // The rows shown in the section: every default row, and the personal rows that are not folded.
    const shown = (scope: ParentNode) => new Set([...scope.querySelectorAll('.rail-section[data-section="applications"] li[data-app-id]')]
      .map((el) => el.getAttribute("data-app-id")));
    const personalShown = (scope: ParentNode) => builtApps.filter((app) => shown(scope).has(app.id)).map((app) => app.id);
    expect(shown(root).has("agent-builder") && shown(root).has("app-builder")).toBe(true);
    expect(personalShown(root)).toHaveLength(5);
    expect(root.querySelector(".rail-more-toggle")).not.toBeNull();
    expect(root.querySelector(".rail-more-count")?.textContent?.trim()).toBe("2");

    // Clicking More expands all 7 registered apps and persists per user.
    root.querySelector<HTMLButtonElement>(".rail-more-toggle")?.click();
    await nextTick();
    expect(personalShown(root)).toHaveLength(builtApps.length);
    expect(localStorage.getItem("ontomato.platform.railMoreExpanded:Ada")).toBe('["applications"]');
    app?.unmount();

    // Another user starts folded; the currently active folded app (App 6) is always visible while App 7 stays folded.
    const bobRoot = await mount(PlatformRail, {
      apps: railApps,
      activeAppId: "built-6",
      account: { userName: "Bob", signOut: vi.fn() },
      preferences: preferences(),
      labels: { ...labels, collapse: "Collapse" },
      collapsed: false,
    });
    // The active row stays visible even though it is beyond the first five.
    expect(personalShown(bobRoot)).toHaveLength(6);
    expect(shown(bobRoot).has("built-6")).toBe(true);
    expect(shown(bobRoot).has("built-7")).toBe(false);
    expect(bobRoot.querySelector(".rail-more-count")?.textContent?.trim()).toBe("1");
    expect(bobRoot.querySelector(".rail-row.active")?.textContent).toContain("App 6");
    app?.unmount();

    // When Ada mounts again, her expanded preference is restored.
    const adaAgain = await mount(PlatformRail, {
      apps: railApps,
      activeAppId: "built-1",
      account,
      preferences: preferences(),
      labels: { ...labels, collapse: "Collapse" },
      collapsed: false,
    });
    expect(personalShown(adaAgain)).toHaveLength(builtApps.length);
  });

  it("omits the More toggle when a section has 5 or fewer personal rows, or when the 6th is active while folded", async () => {
    const fiveBuilt: PlatformApp[] = Array.from({ length: 5 }, (_, i) => ({
      id: `built-${i + 1}`,
      label: `App ${i + 1}`,
      icon: "pages",
      rail: "applications",
      personal: true,
    }));
    const rootFive = await mount(PlatformRail, {
      apps: [{ id: "app-builder", label: "App Builder", icon: "builder", rail: "applications" }, ...fiveBuilt],
      activeAppId: "built-1",
      account,
      preferences: preferences(),
      labels,
      collapsed: false,
    });
    expect(rootFive.querySelector(".rail-more-toggle")).toBeNull();
    app?.unmount();

    const sixBuilt: PlatformApp[] = [...fiveBuilt, { id: "built-6", label: "App 6", icon: "pages", rail: "applications", personal: true }];
    const rootSixActive = await mount(PlatformRail, {
      apps: [{ id: "app-builder", label: "App Builder", icon: "builder", rail: "applications" }, ...sixBuilt],
      activeAppId: "built-6",
      account,
      preferences: preferences(),
      labels,
      collapsed: false,
    });
    expect(rootSixActive.querySelector(".rail-more-toggle")).toBeNull();
    expect(rootSixActive.querySelector(".rail-row.active")?.textContent).toContain("App 6");
  });

  it("reorders only a section's personal rows via drag-and-drop across folded and expanded lists without affecting other rows", async () => {
    const builtApps: PlatformApp[] = Array.from({ length: 7 }, (_, i) => ({
      id: `built-${i + 1}`,
      label: `App ${i + 1}`,
      icon: "pages",
      rail: "applications",
      personal: true,
    }));
    const railApps: PlatformApp[] = [
      { id: "home", label: "Home", icon: "home", rail: "top" },
      { id: "agent-builder", label: "Agent Builder", icon: "agent-builder", rail: "apps" },
      { id: "app-builder", label: "App Builder", icon: "builder", rail: "apps" },
      ...builtApps,
      { id: "ontology", label: "Ontology", icon: "ontology", rail: "apps" },
      { id: "settings", label: "Settings", icon: "settings", rail: "bottom" },
    ];
    const onReorder = vi.fn();
    const onSelect = vi.fn();

    const root = await mount(PlatformRail, {
      apps: railApps,
      activeAppId: "built-6",
      account,
      preferences: preferences(),
      labels: { ...labels, collapse: "Collapse" },
      collapsed: false,
      onReorderPersonal: onReorder,
      onSelectApp: onSelect,
    });

    const itemOf = (id: string) => root.querySelector<HTMLLIElement>(`li[data-app-id="${id}"]`)!;
    // Only personal rows are draggable; the platform's and the domain's rows are not.
    expect(itemOf("home").getAttribute("draggable")).toBe("false");
    expect(itemOf("agent-builder").getAttribute("draggable")).toBe("false");
    expect(itemOf("app-builder").getAttribute("draggable")).toBe("false");
    expect(itemOf("ontology").getAttribute("draggable")).toBe("false");
    expect(itemOf("built-1").getAttribute("draggable")).toBe("true");
    expect(itemOf("built-6").getAttribute("draggable")).toBe("true");

    // Clicking a personal row still selects it.
    itemOf("built-2").querySelector<HTMLButtonElement>(".rail-row")?.click();
    expect(onSelect).toHaveBeenCalledWith("built-2");

    // While folded with built-6 active (built-7 hidden in More), dragging built-6 onto built-2 moves it into top 5
    // and preserves built-7 at the end of the full list.
    const row2 = itemOf("built-2");
    const row6 = itemOf("built-6");
    vi.spyOn(row2, "getBoundingClientRect").mockReturnValue({
      top: 100, bottom: 136, height: 36, left: 0, right: 200, width: 200, x: 0, y: 100, toJSON: () => ({}),
    });
    row6.dispatchEvent(new Event("dragstart", { bubbles: true }));
    await nextTick();
    expect(row6.classList.contains("is-dragging")).toBe(true);

    const overTopHalf = new MouseEvent("dragover", { bubbles: true, cancelable: true, clientY: 105 });
    row2.dispatchEvent(overTopHalf);
    await nextTick();
    expect(row2.classList.contains("drop-before")).toBe(true);

    const dropTopHalf = new MouseEvent("drop", { bubbles: true, cancelable: true, clientY: 105 });
    row2.dispatchEvent(dropTopHalf);
    await nextTick();
    expect(onReorder).toHaveBeenCalledTimes(1);
    expect(onReorder).toHaveBeenLastCalledWith([
      "built-1",
      "built-6",
      "built-2",
      "built-3",
      "built-4",
      "built-5",
      "built-7",
    ]);
    expect(row6.classList.contains("is-dragging")).toBe(false);
    expect(row2.classList.contains("drop-before")).toBe(false);

    // Expand More and drag built-1 after built-7.
    root.querySelector<HTMLButtonElement>(".rail-more-toggle")?.click();
    await nextTick();
    const row1 = itemOf("built-1");
    const row7 = itemOf("built-7");
    vi.spyOn(row7, "getBoundingClientRect").mockReturnValue({
      top: 300, bottom: 336, height: 36, left: 0, right: 200, width: 200, x: 0, y: 300, toJSON: () => ({}),
    });
    row1.dispatchEvent(new Event("dragstart", { bubbles: true }));
    await nextTick();
    row7.dispatchEvent(new MouseEvent("dragover", { bubbles: true, cancelable: true, clientY: 330 }));
    await nextTick();
    expect(row7.classList.contains("drop-after")).toBe(true);
    row7.dispatchEvent(new MouseEvent("drop", { bubbles: true, cancelable: true, clientY: 330 }));
    await nextTick();
    expect(onReorder).toHaveBeenCalledTimes(2);
    expect(onReorder).toHaveBeenLastCalledWith([
      "built-2",
      "built-3",
      "built-4",
      "built-5",
      "built-6",
      "built-7",
      "built-1",
    ]);

    // No-op drop (dragging built-1 onto upper half of built-2) does not emit.
    row1.dispatchEvent(new Event("dragstart", { bubbles: true }));
    await nextTick();
    row2.dispatchEvent(new MouseEvent("dragover", { bubbles: true, cancelable: true, clientY: 105 }));
    await nextTick();
    expect(row2.classList.contains("drop-before")).toBe(false);
    row2.dispatchEvent(new MouseEvent("drop", { bubbles: true, cancelable: true, clientY: 105 }));
    await nextTick();
    expect(onReorder).toHaveBeenCalledTimes(2);
  });

  it("keeps an unpinned floating rail expanded while dragging a personal row", async () => {
    const railApps: PlatformApp[] = [
      { id: "app-builder", label: "App Builder", icon: "builder", rail: "apps" },
      { id: "built-1", label: "App 1", icon: "pages", rail: "applications", personal: true },
      { id: "built-2", label: "App 2", icon: "pages", rail: "applications", personal: true },
    ];
    const root = await mount(PlatformRail, {
      apps: railApps,
      activeAppId: "built-1",
      account,
      preferences: preferences(),
      labels,
      collapsed: true,
    });
    const nav = root.querySelector<HTMLElement>(".platform-rail")!;
    nav.dispatchEvent(new MouseEvent("mouseenter"));
    await nextTick();
    expect(nav.classList.contains("floating")).toBe(true);

    const row1 = root.querySelector<HTMLLIElement>('li[data-app-id="built-1"]')!;
    row1.dispatchEvent(new Event("dragstart", { bubbles: true }));
    nav.dispatchEvent(new MouseEvent("mouseleave"));
    await nextTick();
    expect(nav.classList.contains("floating")).toBe(true);

    row1.dispatchEvent(new Event("dragend", { bubbles: true }));
    await nextTick();
    await nextTick();
    expect(nav.classList.contains("floating")).toBe(false);
  });

  it("expands as a floating overlay on hover when unpinned, stays open while account menu is open, and collapses on leave", async () => {
    const root = await mount(PlatformRail, {
      apps,
      activeAppId: "agents",
      account,
      preferences: preferences({ locales: ["en", "zh-CN"], locale: "en" }),
      labels,
      collapsed: true,
    });
    const nav = root.querySelector<HTMLElement>(".platform-rail")!;
    expect(nav.classList.contains("collapsed")).toBe(true);
    expect(nav.classList.contains("unpinned")).toBe(true);
    expect(nav.classList.contains("floating")).toBe(false);

    // Hover expands the rail as a floating overlay without changing pinned state.
    nav.dispatchEvent(new MouseEvent("mouseenter"));
    await nextTick();
    expect(nav.classList.contains("collapsed")).toBe(false);
    expect(nav.classList.contains("unpinned")).toBe(true);
    expect(nav.classList.contains("floating")).toBe(true);
    expect(root.querySelectorAll(".rail-label")).toHaveLength(apps.length);
    expect([...root.querySelectorAll(".rail-label")].every((el) => el.getAttribute("aria-hidden") === null)).toBe(true);
    expect(root.querySelector(".rail-toggle")?.getAttribute("aria-label")).toBe(labels.expandRail);
    expect(root.querySelector(".rail-toggle")?.getAttribute("aria-pressed")).toBe("false");

    // Opening the account menu keeps the rail expanded even if the pointer leaves the rail box (e.g. into submenu).
    root.querySelector<HTMLButtonElement>(".account-trigger")?.click();
    await nextTick();
    expect(root.querySelector(".platform-account-menu")).not.toBeNull();
    nav.dispatchEvent(new MouseEvent("mouseleave"));
    await nextTick();
    expect(nav.classList.contains("collapsed")).toBe(false);
    expect(nav.classList.contains("unpinned")).toBe(true);
    expect(nav.classList.contains("floating")).toBe(true);

    // Clicking outside closes the account menu and collapses the unpinned rail smoothly.
    document.body.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    await nextTick();
    expect(root.querySelector(".platform-account-menu")).toBeNull();
    expect(nav.classList.contains("collapsed")).toBe(true);
    expect(nav.classList.contains("unpinned")).toBe(true);
    expect(nav.classList.contains("floating")).toBe(false);
  });
});

describe("account menu", () => {
  it("shows only language, theme and sign out at top level and opens locales in a submenu with check mark", async () => {
    const locales = ["en", "zh-CN"];
    const root = await mount(PlatformAccountMenu, {
      account,
      preferences: preferences({ locales, locale: "en" }),
      labels,
      localeNames: { en: "English", "zh-CN": "简体中文" },
    });
    const topItems = [...root.querySelectorAll<HTMLButtonElement>('.platform-account-menu > [role="menuitem"], .menu-submenu-trigger')];
    expect(topItems).toHaveLength(3);
    expect(root.querySelectorAll('[role="menuitemradio"]')).toHaveLength(0);

    // Opening the language item reveals the submenu listing all languages with the active one checked.
    root.querySelector<HTMLButtonElement>(".menu-submenu-trigger")?.click();
    await nextTick();
    const localeItems = [...root.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')];
    expect(localeItems).toHaveLength(locales.length);
    expect(localeItems[0]?.getAttribute("aria-checked")).toBe("true");
    expect(localeItems[0]?.querySelector(".menu-check")).not.toBeNull();
    expect(localeItems[1]?.getAttribute("aria-checked")).toBe("false");
    expect(localeItems[1]?.querySelector(".menu-check")).toBeNull();
  });

  it("hides the language submenu trigger when the edition has a single language", async () => {
    const root = await mount(PlatformAccountMenu, { account, preferences: preferences(), labels });
    expect(root.querySelector(".menu-submenu-trigger")).toBeNull();
    expect(root.querySelector('[role="menuitemradio"]')).toBeNull();
  });

  it("switches theme and language through the host's preferences, and signs out once through the account", async () => {
    const setTheme = vi.fn();
    const setLocale = vi.fn();
    const signOut = vi.fn();
    const onClose = vi.fn();
    const prefs = preferences({ locales: ["en", "zh-CN"], setTheme, setLocale, theme: "dark" });
    const root = await mount(PlatformAccountMenu, {
      account: { userName: "Ada", signOut },
      preferences: prefs,
      labels,
      onClose,
    });
    const rows = [...root.querySelectorAll<HTMLButtonElement>(".menu-row")];
    rows.find((row) => row.textContent?.includes("Light"))?.click();
    expect(setTheme).toHaveBeenCalledWith("light");

    // Open language submenu and select a locale.
    root.querySelector<HTMLButtonElement>(".menu-submenu-trigger")?.click();
    await nextTick();
    root.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')[1]?.click();
    expect(setLocale).toHaveBeenCalledWith("zh-CN");
    expect(onClose).toHaveBeenCalledTimes(1);

    rows.at(-1)?.click();
    // Exactly one sign-out: the account owns it, the menu does not also report one of its own.
    expect(signOut).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("offers the account's API keys only when the host provides them, between the theme and sign out", async () => {
    const without = await mount(PlatformAccountMenu, { account, preferences: preferences(), labels });
    expect(without.textContent).not.toContain("API keys");
    app?.unmount();

    const openApiKeys = vi.fn();
    const onClose = vi.fn();
    const root = await mount(PlatformAccountMenu, {
      account: { userName: "Ada", signOut: vi.fn(), openApiKeys },
      preferences: preferences(),
      labels,
      onClose,
    });
    const rows = [...root.querySelectorAll<HTMLButtonElement>('.platform-account-menu > [role="menuitem"]')];
    expect(rows.map((row) => row.textContent?.trim())).toEqual(["Dark", "API keys", "Sign out"]);
    rows[1]?.click();
    // The host opens its own dialog; the menu only closes.
    expect(openApiKeys).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows My shares shortcut only when the account supplies openShareLinks", async () => {
    const openShareLinks = vi.fn();
    const onClose = vi.fn();
    const root = await mount(PlatformAccountMenu, {
      account: { userName: "Ada", signOut: vi.fn(), openShareLinks },
      preferences: preferences(),
      labels: { ...labels, myShares: "My shares" },
      onClose,
    });
    const rows = [...root.querySelectorAll<HTMLButtonElement>('.platform-account-menu > [role="menuitem"]')];
    expect(rows.map((row) => row.textContent?.trim())).toEqual(["Dark", "My shares", "Sign out"]);
    rows[1]?.click();
    expect(openShareLinks).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("mirrors submenu chevron and keyboard arrow navigation between LTR and RTL", async () => {
    const setLocale = vi.fn();
    const locales = ["en", "zh-CN", "ar"];
    const localeNames = { en: "English", "zh-CN": "简体中文", ar: "العربية" };

    // LTR: ArrowRight opens language submenu and focuses active locale; ArrowLeft closes and restores focus.
    const ltrRoot = await mount(PlatformAccountMenu, {
      account,
      preferences: preferences({ locales, locale: "en", setLocale }),
      labels,
      localeNames,
    });
    const ltrTrigger = ltrRoot.querySelector<HTMLButtonElement>(".menu-submenu-trigger")!;
    expect(ltrTrigger.querySelector(".menu-chevron")?.getAttribute("data-direction")).toBe("ltr");
    ltrTrigger.focus();
    ltrTrigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    await nextTick();
    await nextTick();
    const ltrItems = [...ltrRoot.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')];
    expect(ltrItems).toHaveLength(3);
    expect(document.activeElement).toBe(ltrItems[0]);

    const ltrSubmenu = ltrRoot.querySelector<HTMLElement>(".account-submenu")!;
    ltrSubmenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(ltrItems[1]);
    ltrSubmenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
    await nextTick();
    expect(ltrRoot.querySelector(".account-submenu")).toBeNull();
    expect(document.activeElement).toBe(ltrTrigger);
    app?.unmount();

    // RTL: ArrowLeft opens language submenu, ArrowRight closes it, and keyboard navigation switches back to zh-CN.
    document.documentElement.dir = "rtl";
    try {
      const rtlRoot = await mount(PlatformAccountMenu, {
        account,
        preferences: preferences({ locales, locale: "ar", setLocale }),
        labels,
        localeNames,
      });
      const rtlTrigger = rtlRoot.querySelector<HTMLButtonElement>(".menu-submenu-trigger")!;
      expect(rtlTrigger.querySelector(".menu-chevron")?.getAttribute("data-direction")).toBe("rtl");
      rtlTrigger.focus();
      // ArrowRight does not open in RTL.
      rtlTrigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
      await nextTick();
      expect(rtlRoot.querySelector(".account-submenu")).toBeNull();

      // ArrowLeft opens in RTL and focuses active locale (ar).
      rtlTrigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
      await nextTick();
      await nextTick();
      const rtlItems = [...rtlRoot.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')];
      expect(rtlItems).toHaveLength(3);
      expect(document.activeElement).toBe(rtlItems[2]);

      const rtlSubmenu = rtlRoot.querySelector<HTMLElement>(".account-submenu")!;
      rtlSubmenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true, cancelable: true }));
      expect(document.activeElement).toBe(rtlItems[1]);

      // ArrowRight closes in RTL and restores focus to trigger.
      rtlSubmenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
      await nextTick();
      expect(rtlRoot.querySelector(".account-submenu")).toBeNull();
      expect(document.activeElement).toBe(rtlTrigger);

      // Re-open with ArrowLeft, move to zh-CN, and activate it.
      rtlTrigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
      await nextTick();
      await nextTick();
      rtlRoot.querySelector<HTMLElement>(".account-submenu")!.dispatchEvent(
        new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true, cancelable: true }),
      );
      (document.activeElement as HTMLButtonElement).click();
      expect(setLocale).toHaveBeenCalledWith("zh-CN");
    } finally {
      document.documentElement.dir = "ltr";
    }
  });

  it("stacks the language submenu in narrow RTL viewports, keeps keyboard-focused submenus open on mouseleave, and restores focus to the rail trigger on close", async () => {
    vi.useFakeTimers();
    document.documentElement.dir = "rtl";
    const originalWidth = window.innerWidth;
    const originalHeight = window.innerHeight;
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 320 });
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 400 });
    try {
      const root = await mount(PlatformRail, {
        apps,
        activeAppId: "agents",
        account,
        preferences: preferences({ locales: ["en", "zh-CN", "ar"], locale: "ar" }),
        labels,
        collapsed: false,
      });
      const trigger = root.querySelector<HTMLButtonElement>(".account-trigger")!;
      trigger.focus();
      trigger.click();
      await nextTick();

      const menu = root.querySelector<HTMLElement>(".platform-account-menu")!;
      const langTrigger = root.querySelector<HTMLButtonElement>(".menu-submenu-trigger")!;
      vi.spyOn(menu, "getBoundingClientRect").mockReturnValue({
        left: 120, right: 300, top: 240, bottom: 360, width: 180, height: 120, x: 120, y: 240, toJSON: () => ({}),
      });
      vi.spyOn(langTrigger, "getBoundingClientRect").mockReturnValue({
        left: 124, right: 296, top: 244, bottom: 276, width: 172, height: 32, x: 124, y: 244, toJSON: () => ({}),
      });

      langTrigger.focus();
      langTrigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
      await nextTick();
      await nextTick();

      const submenu = root.querySelector<HTMLElement>(".account-submenu")!;
      expect(submenu.classList.contains("stacked")).toBe(true);
      expect(submenu.querySelector(".account-submenu-list")).not.toBeNull();

      // Mouseleave does not close a keyboard-focused submenu.
      submenu.dispatchEvent(new MouseEvent("mouseleave"));
      vi.advanceTimersByTime(200);
      await nextTick();
      expect(root.querySelector(".account-submenu")).not.toBeNull();

      // Closing the primary account menu via Escape restores focus to the rail account button.
      langTrigger.focus();
      menu.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
      await nextTick();
      await nextTick();
      expect(root.querySelector(".platform-account-menu")).toBeNull();
      expect(document.activeElement).toBe(trigger);
    } finally {
      Object.defineProperty(window, "innerWidth", { configurable: true, value: originalWidth });
      Object.defineProperty(window, "innerHeight", { configurable: true, value: originalHeight });
      document.documentElement.dir = "ltr";
      vi.useRealTimers();
    }
  });
});

describe("the menu of an application whose pages are its own menu", () => {
  it("lists pages by group and marks the current one with the selected band", async () => {
    const onSelect = vi.fn();
    const root = await mount(AppPanelPages, {
      groups: [
        { key: "ontology", label: "Ontology", pages: [{ id: "/objects", label: "Object types", icon: "objects" }] },
        { key: "assets", label: "Assets", pages: [{ id: "/metrics", label: "Metric views", icon: "pages" }] },
      ],
      activePageId: "/objects",
      onSelectPage: onSelect,
    });
    expect([...root.querySelectorAll(".group-heading")].map((g) => g.textContent)).toEqual(["Ontology", "Assets"]);
    const active = root.querySelector(".page-row.active");
    expect(active?.textContent).toContain("Object types");
    root.querySelector<HTMLButtonElement>(".page-row.active")?.click();
    expect(onSelect).toHaveBeenCalledWith("/objects");
  });

  it("shows unavailable group rows and unavailable foot entries as disabled without firing selectPage", async () => {
    const onSelect = vi.fn();
    const root = await mount(AppMenu, {
      title: "Knowledge",
      groups: [{ key: "knowledge", label: "Knowledge", items: [{ id: "feedback", label: "User feedback", icon: "pages", unavailableHint: "Moving here" }] }],
      foot: { id: "/settings/models", label: "Models", icon: "pages", unavailableHint: "Coming soon" },
      activeId: null,
      onSelect,
    });
    const unavailableRows = [...root.querySelectorAll<HTMLElement>(".page-row.unavailable")];
    expect(unavailableRows).toHaveLength(2);
    expect(unavailableRows[0]?.tagName).toBe("SPAN");
    expect(unavailableRows[0]?.getAttribute("aria-disabled")).toBe("true");
    expect(unavailableRows[0]?.getAttribute("data-tooltip")).toBe("Moving here");

    const footRow = root.querySelector<HTMLElement>(".page-foot .page-row.unavailable");
    expect(footRow?.tagName).toBe("SPAN");
    expect(footRow?.getAttribute("aria-disabled")).toBe("true");
    expect(footRow?.getAttribute("data-tooltip")).toBe("Coming soon");
    footRow?.click();
    expect(onSelect).not.toHaveBeenCalled();

    const options = [...root.querySelectorAll<HTMLOptionElement>(".mobile-page-select option")];
    expect(options.map((opt) => ({ value: opt.value, disabled: opt.disabled }))).toEqual([
      { value: "feedback", disabled: true },
      { value: "/settings/models", disabled: true },
    ]);
  });

  it("renders AppMenu with title, overlaid icons, mobile select, and strictly single active item", async () => {
    const onSelect = vi.fn();
    const root = await mount(AppMenu, {
      title: "Ontology manager",
      groups: [
        {
          key: "facts",
          label: "Facts",
          items: [
            { id: "/ontology/playground", label: "Ontology graph" },
            { id: "/ontology/objects", label: "Object types" },
            { id: "/ontology/knowledge", label: "Business knowledge" },
          ],
        },
        {
          key: "capabilities",
          label: "Capabilities",
          items: [
            { id: "/ontology/assets/actions", label: "Actions" },
          ],
        },
      ],
      icons: {
        "/ontology/playground": "network",
        "/ontology/objects": "boxes",
        "/ontology/knowledge": "book-open",
        "/ontology/assets/actions": "mouse-pointer-click",
      },
      activeId: "/ontology/playground",
      ariaLabel: "Pages",
      onSelect,
    });

    expect(root.querySelector(".app-menu-title")?.textContent).toBe("Ontology manager");
    const activeRows = root.querySelectorAll(".page-row.active");
    expect(activeRows).toHaveLength(1);
    expect(activeRows[0]?.getAttribute("aria-current")).toBe("page");
    expect(activeRows[0]?.textContent).toContain("Ontology graph");

    const rows = [...root.querySelectorAll<HTMLButtonElement>(".page-row")];
    rows.find((row) => row.textContent?.includes("Business knowledge"))?.click();
    expect(onSelect).toHaveBeenCalledWith("/ontology/knowledge");

    const select = root.querySelector<HTMLSelectElement>(".mobile-page-select");
    expect(select?.value).toBe("/ontology/playground");
  });

  it("highlights the parent menu entry for hidden child entry routes without false sibling prefix matches", async () => {
    const groups = [
      {
        key: "facts",
        label: "Facts",
        items: [
          { id: "/ontology/objects", label: "Object types" },
          { id: "/ontology/relations", label: "Relation types" },
        ],
      },
    ];
    const childRoot = await mount(AppMenu, {
      title: "Ontology manager",
      groups,
      activeId: "/ontology/relations/detail",
      ariaLabel: "Pages",
    });
    const activeRows = childRoot.querySelectorAll(".page-row.active");
    expect(activeRows).toHaveLength(1);
    expect(activeRows[0]?.textContent).toContain("Relation types");
    expect(childRoot.querySelector<HTMLSelectElement>(".mobile-page-select")?.value).toBe("/ontology/relations");
    app?.unmount();

    const siblingRoot = await mount(AppMenu, {
      title: "Ontology manager",
      groups,
      activeId: "/ontology/relations-extra",
      ariaLabel: "Pages",
    });
    expect(siblingRoot.querySelectorAll(".page-row.active")).toHaveLength(0);
  });

  it("renders #item-trailing slot on AppPanelPages and AppMenu and formats mobile options via itemTrailingText", async () => {
    const groups = [
      {
        key: "facts",
        label: "Facts",
        items: [
          { id: "/ontology/playground", label: "Ontology graph" },
          { id: "/ontology/objects", label: "Object types" },
          { id: "/ontology/knowledge", label: "Business knowledge" },
        ],
      },
    ];
    const foot = { id: "/settings/models", label: "Models" };
    const root = await mount(
      AppMenu,
      {
        title: "Ontology manager",
        groups,
        foot,
        itemTrailingText: {
          "/ontology/playground": "Beta",
          "/ontology/objects": "(18)",
          "/ontology/knowledge": null,
          "/settings/models": "v2",
        },
        activeId: "/ontology/objects",
        ariaLabel: "Pages",
      },
      {
        "item-trailing": ({ item }: { item: { id: string; label: string } }) =>
          item.id === "/ontology/objects"
            ? h("span", { class: "custom-trailing", "data-id": item.id }, "18")
            : item.id === "/settings/models"
              ? h("span", { class: "custom-foot-trailing" }, "v2")
              : null,
      },
    );

    const objectsRow = [...root.querySelectorAll(".page-row")].find((row) => row.textContent?.includes("Object types"));
    expect(objectsRow?.querySelector(".custom-trailing")?.textContent).toBe("18");
    expect(objectsRow?.querySelector(".custom-trailing")?.getAttribute("data-id")).toBe("/ontology/objects");
    const playgroundRow = [...root.querySelectorAll(".page-row")].find((row) => row.textContent?.includes("Ontology graph"));
    expect(playgroundRow?.querySelector(".custom-trailing")).toBeNull();
    // Empty trailing wrapper collapses via :empty (zero element children and no text content).
    const emptyTrailing = playgroundRow?.querySelector(".page-trailing");
    expect(emptyTrailing?.childElementCount).toBe(0);
    expect(emptyTrailing?.textContent).toBe("");
    const footRow = root.querySelector(".page-foot .page-row");
    expect(footRow?.querySelector(".custom-foot-trailing")?.textContent).toBe("v2");

    // Mobile <select> uses itemTrailingText verbatim without count-specific formatting.
    const optionTexts = [...root.querySelectorAll(".mobile-page-select option")].map((opt) => opt.textContent?.trim());
    expect(optionTexts).toEqual([
      "Ontology graph Beta",
      "Object types (18)",
      "Business knowledge",
      "Models v2",
    ]);
  });
});

describe("platform shell", () => {
  /* The application is one surface on the rail's ground: it fills the rest of the page and only its left corners round. */
  it("puts the application on the rail as one surface", async () => {
    const root = await mount(
      PlatformShell,
      { apps, activeAppId: "agents", account, preferences: preferences(), labels, collapsed: false },
      { default: () => h("div", { class: "workspace-slot" }) },
    );
    const app = root.querySelector(".platform-app");
    expect(app).not.toBeNull();
    // The application's content sits inside the surface, beside the rail.
    expect(app?.querySelector(".workspace-slot")).not.toBeNull();
  });

  it("starts collapsed unless the reader pinned it open, isolated per user", async () => {
    const fresh = await mount(PlatformShell, { apps, activeAppId: "agents", account, preferences: preferences(), labels }, { default: () => h("div") });
    // The rail is collapsed on a fresh load, whatever the screen width: the applications open full page.
    expect(fresh.querySelector(".platform-shell")?.classList.contains("rail-collapsed")).toBe(true);
    expect(fresh.querySelector(".platform-rail-slot")?.classList.contains("slot-collapsed")).toBe(true);
    app?.unmount();

    localStorage.setItem("ontomato.platform.railCollapsed:Ada", "false");
    const remembered = await mount(PlatformShell, { apps, activeAppId: "agents", account, preferences: preferences(), labels }, { default: () => h("div") });
    expect(remembered.querySelector(".platform-shell")?.classList.contains("rail-collapsed")).toBe(false);
    expect(remembered.querySelector(".platform-rail-slot")?.classList.contains("slot-collapsed")).toBe(false);
    app?.unmount();

    // Another user does not inherit Ada's pinned state.
    const otherUser = await mount(
      PlatformShell,
      { apps, activeAppId: "agents", account: { userName: "Bob", signOut: vi.fn() }, preferences: preferences(), labels },
      { default: () => h("div") },
    );
    expect(otherUser.querySelector(".platform-shell")?.classList.contains("rail-collapsed")).toBe(true);
    app?.unmount();

    // Without a signed-in account (open-source edition), the unscoped key is used.
    localStorage.setItem("ontomato.platform.railCollapsed", "false");
    const anonymous = await mount(
      PlatformShell,
      { apps, activeAppId: "agents", account: null, preferences: preferences(), labels },
      { default: () => h("div") },
    );
    expect(anonymous.querySelector(".platform-shell")?.classList.contains("rail-collapsed")).toBe(false);
  });

  it("keeps the rail slot collapsed while floating on hover so page content is not narrowed", async () => {
    const root = await mount(PlatformShell, { apps, activeAppId: "agents", account, preferences: preferences(), labels }, { default: () => h("div") });
    const slot = root.querySelector(".platform-rail-slot")!;
    const nav = root.querySelector<HTMLElement>(".platform-rail")!;
    expect(slot.classList.contains("slot-collapsed")).toBe(true);
    expect(slot.classList.contains("collapsed")).toBe(false);
    expect(nav.classList.contains("floating")).toBe(false);

    nav.dispatchEvent(new MouseEvent("mouseenter"));
    await nextTick();
    expect(slot.classList.contains("slot-collapsed")).toBe(true);
    expect(slot.classList.contains("collapsed")).toBe(false);
    expect(nav.classList.contains("floating")).toBe(true);
    expect(nav.classList.contains("collapsed")).toBe(false);

    // Pinning from the floating state expands the layout slot and keeps the rail open after mouseleave.
    root.querySelector<HTMLButtonElement>(".rail-toggle")?.click();
    await nextTick();
    expect(slot.classList.contains("slot-collapsed")).toBe(false);
    expect(nav.classList.contains("floating")).toBe(false);
    nav.dispatchEvent(new MouseEvent("mouseleave"));
    await nextTick();
    expect(nav.classList.contains("collapsed")).toBe(false);
  });

  it("lets a controlled value win over the stored one", async () => {
    localStorage.setItem("ontomato.platform.railCollapsed:Ada", "true");
    const root = await mount(
      PlatformShell,
      { apps, activeAppId: "agents", account, preferences: preferences(), labels, collapsed: false },
      { default: () => h("div") },
    );
    expect(root.querySelector(".platform-shell")?.classList.contains("rail-collapsed")).toBe(false);
  });

  it("writes the reader's pin choice back per user and reports it to the host", async () => {
    const onUpdate = vi.fn();
    const root = await mount(
      PlatformShell,
      {
        apps,
        activeAppId: "agents",
        account,
        preferences: preferences(),
        labels,
        "onUpdate:collapsed": onUpdate,
      },
      { default: () => h("div") },
    );
    const shell = root.querySelector(".platform-shell");
    const startedCollapsed = shell?.classList.contains("rail-collapsed") === true;
    root.querySelector<HTMLButtonElement>(".rail-toggle")?.click();
    await nextTick();
    // The toggle flips whichever state the shell started in, and that choice is what gets remembered per user.
    expect(onUpdate).toHaveBeenLastCalledWith(!startedCollapsed);
    expect(localStorage.getItem("ontomato.platform.railCollapsed:Ada")).toBe(String(!startedCollapsed));
    expect(shell?.classList.contains("rail-collapsed")).toBe(!startedCollapsed);

    root.querySelector<HTMLButtonElement>(".rail-toggle")?.click();
    await nextTick();
    expect(onUpdate).toHaveBeenLastCalledWith(startedCollapsed);
    expect(localStorage.getItem("ontomato.platform.railCollapsed:Ada")).toBe(String(startedCollapsed));
    expect(shell?.classList.contains("rail-collapsed")).toBe(startedCollapsed);
  });
});
