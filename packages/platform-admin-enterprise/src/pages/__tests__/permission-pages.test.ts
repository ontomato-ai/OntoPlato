import { describe, expect, it } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import { installPageGuard } from "@ontomato/platform-admin";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { enterprisePlatformGroup, enterprisePlatformPages } from "../../navigation";
import { enterprisePlatformRoutes } from "../../start";
import { grantedAccess } from "../../__tests__/harness";

const navigation = { groups: [enterprisePlatformGroup], pages: enterprisePlatformPages };

async function land(path: string, granted: string[]) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      ...enterprisePlatformRoutes().filter((route) => route.path.startsWith(platformRoutes.permissions.path)),
      // 模拟应用目录中的治理面板入口路由。
      { path: platformRoutes.members.path, component: { template: "<p>MembersPanel</p>" } },
      { path: platformRoutes.roles.path, component: { template: "<p>RolesPanel</p>" } },
      { path: platformRoutes.policies.path, component: { template: "<p>PoliciesPanel</p>" } },
      { path: platformRoutes.organization.path, component: { template: "<p>OrganizationPanel</p>" } },
      { ...platformRoutes.ontology, component: { template: "<p />" } },
    ],
  });
  installPageGuard(router, navigation, grantedAccess(granted), platformRoutes.permissions.path);
  await router.push(path);
  return router.currentRoute.value.fullPath;
}

describe("权限管理的四页", () => {
  it("四个治理页由应用目录提供面板入口", async () => {
    expect(enterprisePlatformRoutes().some((route) => route.path === platformRoutes.members.path)).toBe(false);
    expect(enterprisePlatformRoutes().some((route) => route.path === platformRoutes.roles.path)).toBe(false);
    expect(enterprisePlatformRoutes().some((route) => route.path === platformRoutes.policies.path)).toBe(false);
    expect(enterprisePlatformRoutes().some((route) => route.path === platformRoutes.organization.path)).toBe(false);
    expect(await land("/permissions/roles", ["role-management"])).toBe("/permissions/roles");
    expect(await land("/permissions/policies", ["position-management"])).toBe("/permissions/policies");
    expect(await land("/permissions/organization", ["position-management"])).toBe("/permissions/organization");
    expect(await land("/permissions/members", ["user-management"])).toBe("/permissions/members");
  });

  it("应用自己的地址落到账号能打开的成员页", async () => {
    expect(await land("/permissions", ["user-management", "role-management"])).toBe("/permissions/members");
  });

  it("原来的页签地址转到对应的页", async () => {
    const all = ["user-management", "role-management", "position-management"];
    expect(await land("/permissions?tab=organization", all)).toBe("/permissions/organization");
    expect(await land("/permissions?tab=policies", all)).toBe("/permissions/policies");
    expect(await land("/permissions?tab=roles", all)).toBe("/permissions/roles");
    expect(await land("/permissions?tab=members", all)).toBe("/permissions/members");
    expect(await land("/permissions?tab=unknown", all)).toBe("/permissions/members");
  });
});
