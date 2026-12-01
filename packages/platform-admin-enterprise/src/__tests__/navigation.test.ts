import { describe, expect, it } from "vitest";
import { availableGroups, availablePages, type PlatformNavigation } from "@ontomato/platform-admin";
import { enterprisePlatformGroup, enterprisePlatformPages } from "../navigation";
import { grantedAccess } from "./harness";

/** 本体服务的整条导航：本体组两页加企业平台管理组，统一按应用目录入口过滤。 */
const navigation: PlatformNavigation = {
  groups: [{ key: "ontology", titleKey: "nav.groupOntology" }, enterprisePlatformGroup],
  pages: [
    { path: "/objects", titleKey: "nav.objectTypes", group: "ontology", ownHeader: true },
    { path: "/data", titleKey: "nav.dataBrowser", group: "ontology", ownHeader: true },
    ...enterprisePlatformPages,
  ],
};

describe("企业本体服务导航使用应用目录的入口结果", () => {
  it("只列获准页面和含获准页面的组", () => {
    const access = grantedAccess(["/settings/records/system-monitor"]);
    const paths = availablePages(navigation, access).map(({ path }) => path);
    expect(paths).toEqual(expect.arrayContaining(["/settings/records/system-monitor"]));
    expect(paths).not.toContain("/permissions/members");
    expect(paths).not.toContain("/permissions/roles");
    expect(paths).not.toContain("/permissions/policies");
    expect(paths).not.toContain("/settings/records/audit-log");
    expect(paths).not.toContain("/settings/system-config/general");
    const groups = availableGroups(navigation, access).map(({ key }) => key);
    expect(groups).toContain("platform");
    expect(groups).not.toContain("ontology");
  });

  it("本体组各页同样按获准入口显示", () => {
    const access = grantedAccess(["/data", "/settings/records/system-monitor"]);
    const paths = availablePages(navigation, access).map(({ path }) => path);
    expect(paths).toEqual(expect.arrayContaining([
      "/data",
      "/settings/records/system-monitor",
    ]));
    expect(paths).not.toContain("/settings/model-config/usage");
    expect(paths).not.toContain("/settings/model-config/providers");
    expect(paths).not.toContain("/settings/system-config/general");
    expect(paths).not.toContain("/settings/system-config/data-adapters");
    expect(paths).not.toContain("/permissions/roles");
    expect(paths).not.toContain("/settings/records/audit-log");
    expect(availableGroups(navigation, access).map(({ key }) => key)).toEqual(
      expect.arrayContaining(["ontology", "platform"])
    );
  });

  it("平台管理组的每一页都带分组、图标与说明", () => {
    // 每页自己声明标题、一句说明与图标；页头与第二栏都读它。
    expect(enterprisePlatformPages.every((page) => page.group === "platform" && page.icon && page.descriptionKey)).toBe(true);
    expect(enterprisePlatformPages.map(({ path }) => path)).toEqual(["/settings/records/system-monitor"]);
  });

  it("未获准入口的账号没有可用页面", () => {
    expect(availablePages(navigation, grantedAccess([]))).toEqual([]);
  });
});
