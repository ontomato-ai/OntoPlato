import { beforeEach, describe, expect, it, vi } from "vitest";
import { catalogueEntryAccess, useApplicationCatalog } from "@ontomato/platform-web";
import { platformRoutes } from "@ontomato/platform-shell/routes";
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

describe("企业回合诊断入口", () => {
  it("并发读取共用一次目录请求，加载后按诊断入口显示", async () => {
    request.mockResolvedValue(Response.json({ success: true, data: enterpriseApplicationCatalog(["observer"]) }));
    const access = catalogueEntryAccess();
    expect(access.canEnter(platformRoutes.diagnosis.path)).toBe(false);
    await Promise.all([access.load(), access.load()]);
    expect(request).toHaveBeenCalledTimes(1);
    expect(access.canEnter(platformRoutes.diagnosis.path)).toBe(true);
    await access.load();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("目录失败后随组件挂载再次读取，沿用同一个失败状态", async () => {
    request.mockResolvedValue(Response.json({ success: false, message: "目录不可用" }));
    const access = catalogueEntryAccess();
    await access.load();
    expect(access.error).toBe("目录不可用");
    await access.load();
    expect(request).toHaveBeenCalledTimes(1);
    expect(access.canEnter(platformRoutes.diagnosis.path)).toBe(false);
  });
});
