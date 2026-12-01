import { platformRoutes as routes } from "@ontomato/platform-shell/routes";
import { Building2, ShieldCheck, UserCog, Users } from "lucide-vue-next";
import { platformGroups, platformPages, type PlatformPage } from "@ontomato/platform-admin";

/**
 * 企业独有的平台管理页：权限管理的四页（成员、角色、权限策略、组织架构）。每页是所属应用第二栏
 * 的一项：地址、标题、说明只在这里声明一次，第二栏、页头、选中项和路由守卫都读它。智能体不再有独立的
 * 主体页：智能体在本体管理器产品层的“智能体设置”里配置，执行权限也在那一页。
 */
export const enterprisePages = {
  members: {
    path: routes.members.path,
    titleKey: "permissionCenter.memberTab",
    descriptionKey: "permissionCenter.descriptions.members",
    icon: Users,
    group: "platform",
  },
  roles: {
    path: routes.roles.path,
    titleKey: "permissionCenter.roleTab",
    descriptionKey: "permissionCenter.descriptions.roles",
    icon: UserCog,
    group: "platform",
  },
  policies: {
    path: routes.policies.path,
    titleKey: "permissionCenter.policyTab",
    descriptionKey: "permissionCenter.descriptions.policies",
    icon: ShieldCheck,
    group: "platform",
  },
  organization: {
    path: routes.organization.path,
    titleKey: "permissionCenter.organizationTab",
    descriptionKey: "permissionCenter.descriptions.organization",
    icon: Building2,
    group: "platform",
  },
} satisfies Record<string, PlatformPage>;

/** 企业版的平台管理组（排在本体、资产、知识三组之后）。 */
export const enterprisePlatformGroup = platformGroups.platform;

/** 企业版平台管理组的系统设置原生页。 */
export const enterprisePlatformPages: readonly PlatformPage[] = [
  platformPages.systemMonitor,
];

/** 权限管理原来的页签地址（`/permissions?tab=`）对应的页。 */
export const permissionTabPages: Readonly<Record<string, string>> = {
  members: enterprisePages.members.path,
  roles: enterprisePages.roles.path,
  policies: enterprisePages.policies.path,
  organization: enterprisePages.organization.path,
};
