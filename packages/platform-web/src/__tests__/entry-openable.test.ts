import { beforeEach, describe, expect, it } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import { resetApplicationCatalog, useApplicationCatalog } from "../catalog";
import { canOpenEntry, catalogueEntryAccess, normalizeEntryAddress } from "../entry-access";
import { managerRoutes } from "../manager-routes";

describe("entry openability from loaded navigation catalogue", () => {
  beforeEach(() => {
    resetApplicationCatalog();
  });

  it("normalizes query strings, fragments, and trailing slashes", () => {
    expect(normalizeEntryAddress("/ontology/metric-views/detail?selected=mv-1#top")).toBe("/ontology/metric-views/detail");
    expect(normalizeEntryAddress("/permissions/roles/")).toBe("/permissions/roles");
    expect(normalizeEntryAddress("/")).toBe("/");
    expect(normalizeEntryAddress("https://example.com/foo")).toBeNull();
    expect(normalizeEntryAddress("//evil.example/path")).toBeNull();
    expect(normalizeEntryAddress("")).toBeNull();
  });

  it("does not guess openability while the navigation catalogue is loading or failed", () => {
    const catalogue = useApplicationCatalog();
    expect(catalogue.loading.value).toBe(true);
    expect(canOpenEntry("/permissions/members/detail?selected=u1")).toBe(false);

    catalogue.loading.value = false;
    catalogue.error.value = "Network failure";
    expect(canOpenEntry("/permissions/members/detail?selected=u1")).toBe(false);
  });

  it("decides openability from entryPaths, app root/home, and legacy redirect targets", () => {
    const catalogue = useApplicationCatalog();
    catalogue.applications.value = [
      {
        id: "browser",
        kind: "native",
        rail: "top",
        category: "business",
        sort: 10,
        ownerService: "data-engine",
        scheduleAdapter: null,
        releaseId: null,
        names: { en: "Browser" },
        descriptions: {},
        icon: "objects",
        entry: { path: "/browser", home: "/browser/data", renderer: "browser", entryKey: "browser-data" },
        entryPaths: ["/browser/data"],
        groups: [],
        singleEntry: true,
        allowStandalone: false,
      },
      {
        id: "permissions",
        kind: "native",
        rail: "bottom",
        category: "admin",
        sort: 20,
        ownerService: "data-engine",
        scheduleAdapter: null,
        releaseId: null,
        names: { en: "Permissions" },
        descriptions: {},
        icon: "shield",
        entry: { path: "/permissions", home: "/permissions/members", renderer: "permissions", entryKey: "permissions-members" },
        entryPaths: ["/permissions/members", "/permissions/members/detail"],
        groups: [],
        singleEntry: false,
        allowStandalone: false,
      },
    ];

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        ...managerRoutes(),
        { path: "/browser/data", component: { template: "<div />" } },
        { path: "/:pathMatch(.*)*", name: "unknown", component: { template: "<div />" } },
      ],
    });

    const access = catalogueEntryAccess();
    expect(access.canEnter("/permissions/members/detail?selected=u1")).toBe(true);
    expect(access.canEnter("/permissions/roles/detail?selected=r1")).toBe(false);

    expect(canOpenEntry("/permissions/members/detail?selected=u1", router)).toBe(true);
    expect(canOpenEntry("/permissions/roles/detail?selected=r1", router)).toBe(false);
    expect(canOpenEntry("/ontology/metric-views/detail?selected=mv-1", router)).toBe(false);
    expect(canOpenEntry("/browser", router)).toBe(true);
    // Legacy redirect `/browser/data/:className` resolves to `/browser/data`, which is in entryPaths.
    expect(canOpenEntry("/browser/data/Order", router)).toBe(true);
    // `/browser/views` is NOT in entryPaths, so it cannot be opened.
    expect(canOpenEntry("/browser/views?selected=Order~1", router)).toBe(false);
  });

  it("opens a panel application at its platform entry once any of its pages opens", () => {
    const catalogue = useApplicationCatalog();
    const panelApplication = (id: string, entryPaths: string[]) => ({
      id,
      kind: "product" as const,
      rail: "shortcuts" as const,
      category: "business" as const,
      sort: 100,
      ownerService: "data-engine",
      scheduleAdapter: null,
      releaseId: null,
      names: { en: id },
      descriptions: {},
      icon: "app-window",
      entry: { path: `/applications/${id}/catalog`, renderer: "panels", entryKey: "catalog" },
      entryPaths,
      groups: [],
      singleEntry: true,
    });
    catalogue.applications.value = [
      // The declared entry is a page, not the platform entry the gallery and favorites link to.
      panelApplication("roster", ["/applications/roster/catalog", "/applications/roster/detail"]),
      panelApplication("locked", []),
    ];
    catalogue.loading.value = false;

    expect(canOpenEntry("/applications/roster")).toBe(true);
    expect(canOpenEntry("/applications/roster/catalog")).toBe(true);
    expect(canOpenEntry("/applications/locked")).toBe(false);
  });
});
