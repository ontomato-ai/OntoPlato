import { beforeEach, describe, expect, it, vi } from "vitest";
import { catalogueEntryAccess, hasOntologyServiceEntry, useApplicationCatalog } from "@ontomato/platform-web";
import { enterpriseApplicationCatalog } from "./application-catalog";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@ontomato/workbench-ui", async importOriginal => ({
  ...await importOriginal<typeof import("@ontomato/workbench-ui")>(),
  nodeApiRequest: request,
}));

beforeEach(() => {
  request.mockReset();
  const catalog = useApplicationCatalog();
  catalog.applications.value = [];
  catalog.loading.value = true;
  catalog.error.value = null;
});

describe("企业本体服务入口", () => {
  it("目录没有本体服务所属的获准应用时不显示入口", async () => {
    const apps = enterpriseApplicationCatalog([]).filter(app => app.ownerService === "workbench");
    request.mockResolvedValue(Response.json({ success: true, data: apps }));
    await catalogueEntryAccess().load();
    expect(hasOntologyServiceEntry()).toBe(false);
  });

  it("功能区与后台页签读到的是同一个获准应用结果", async () => {
    request.mockResolvedValue(Response.json({ success: true, data: enterpriseApplicationCatalog(["audit-logs"]) }));
    expect(hasOntologyServiceEntry()).toBe(false);
    await catalogueEntryAccess().load();
    expect(hasOntologyServiceEntry()).toBe(true);
  });
});
