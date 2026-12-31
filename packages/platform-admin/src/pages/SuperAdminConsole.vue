<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Activity, AppWindow, Building2, KeyRound, Languages, LogOut, Moon, Package, Sun, Users } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { getUserInfo } from "@ontomato/platform-auth";
import { PlatformPageHeader, providePageActions } from "@ontomato/platform-shell";
import { usePlatformHost } from "../context";
import { platformPages } from "../pages";
import { usePlatformAdminApi, usePlatformAdminContext } from "../context";
import { promptPasswordReset } from "./reset-password";
import SuperAdminAccounts from "./SuperAdminAccounts.vue";
import SuperAdminDomains from "./SuperAdminDomains.vue";
import SuperAdminIdentityPlugins from "./SuperAdminIdentityPlugins.vue";
import SuperAdminMarket from "./SuperAdminMarket.vue";
import SuperAdminSystemMonitor from "./SuperAdminSystemMonitor.vue";
import SuperAdminTabAppearance from "./SuperAdminTabAppearance.vue";

/**
 * The console has six entries on the left; the current entry is kept in ?section= so it survives refresh. All pages use
 * the shared platform header: title, one-line description, and page actions on the right. System Monitor reuses the same
 * page as system settings, including its declared title and description, with version and build information added on top.
 */
const sections = [
  {
    name: "domains",
    labelKey: "superAdmin.domainsSection",
    descriptionKey: "superAdmin.descriptions.domains",
    icon: Building2,
    component: SuperAdminDomains,
  },
  {
    name: "accounts",
    labelKey: "superAdmin.accountsSection",
    descriptionKey: "superAdmin.descriptions.accounts",
    icon: Users,
    component: SuperAdminAccounts,
  },
  {
    name: "appearance",
    labelKey: "superAdmin.appearanceSection",
    descriptionKey: "superAdmin.tabAppearanceDesc",
    icon: AppWindow,
    component: SuperAdminTabAppearance,
  },
  {
    name: "identity-plugins",
    labelKey: "superAdmin.identityPluginsSection",
    descriptionKey: "superAdmin.descriptions.identityPlugins",
    icon: KeyRound,
    component: SuperAdminIdentityPlugins,
  },
  {
    name: "market",
    labelKey: "superAdmin.marketSection",
    descriptionKey: "superAdmin.descriptions.market",
    icon: Package,
    component: SuperAdminMarket,
  },
  {
    name: "services",
    labelKey: platformPages.systemMonitor.titleKey,
    descriptionKey: platformPages.systemMonitor.descriptionKey,
    icon: Activity,
    component: SuperAdminSystemMonitor,
  },
];

/** 当前一页交给页头的操作（新建域、刷新）。 */
const pageActions = providePageActions();

const { t } = useI18n();
const { auth } = usePlatformAdminContext();
const adminApi = usePlatformAdminApi();
const { preferences } = usePlatformHost();
const route = useRoute();
const router = useRouter();

const activeSection = computed(
  () => sections.find((section) => section.name === route.query.section) ?? sections[0]
);

const domainNames = ref<Record<string, string>>({});

async function loadDomainNames(): Promise<void> {
  try {
    const res = await adminApi.listDomainsWithAdmins();
    const rows = Array.isArray(res.data) ? res.data as Array<{ id?: unknown; name?: unknown }> : [];
    domainNames.value = Object.fromEntries(
      rows
        .filter((row) => typeof row.id === "string" && typeof row.name === "string" && row.name.trim())
        .map((row) => [row.id as string, (row.name as string).trim()])
    );
  } catch {
    domainNames.value = {};
  }
}

watch(activeSection, (section) => {
  if (section.name === "identity-plugins") void loadDomainNames();
}, { immediate: true });

function selectSection(name: string) {
  router.replace({ query: { ...route.query, section: name } });
}

/** 当前登录的 superAdmin，与平台其他页面的展示口径一致。 */
const userName = computed(() => {
  const info = getUserInfo();
  return info?.userName || info?.loginCode || info?.userId || "";
});

function changeOwnPassword() {
  // 路由守卫只让已登录的 superAdmin 进入控制台，登录信息里必有 userId。
  promptPasswordReset(t, adminApi, getUserInfo()!.userId!, t("hotData.newPassword"), t("superAdmin.changePassword"));
}

function localeLabel(locale: string) {
  return `lang.${locale.replace("-", "")}`;
}
</script>

<template>
  <div class="super-admin-console platform-page">
    <header class="console-header">
      <h1 class="header-title">{{ t("superAdmin.title") }}</h1>
      <div class="header-right">
        <span class="user-name">{{ userName }}</span>
        <el-button text @click="changeOwnPassword">
          {{ t("superAdmin.changePassword") }}
        </el-button>
        <el-dropdown v-if="preferences.locales.length > 1" trigger="click" @command="preferences.setLocale">
          <el-button text :icon="Languages" :data-tooltip="t('lang.switch')" />
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-for="locale in preferences.locales" :key="locale" :command="locale">
                {{ t(localeLabel(locale)) }}
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button
          text
          :icon="preferences.theme.value === 'dark' ? Sun : Moon"
          :data-tooltip="preferences.theme.value === 'dark' ? t('theme.light') : t('theme.dark')"
          @click="preferences.setTheme(preferences.theme.value === 'dark' ? 'light' : 'dark')"
        />
        <el-popconfirm
          :title="t('user.logoutConfirm')"
          :confirm-button-text="t('user.logout')"
          :cancel-button-text="t('common.cancel')"
          width="220"
          @confirm="auth.signOut()"
        >
          <template #reference>
            <el-button class="platform-logout" text>
              <el-icon><LogOut :size="16" /></el-icon>
              <span>{{ t("user.logout") }}</span>
            </el-button>
          </template>
        </el-popconfirm>
      </div>
    </header>

    <div class="console-body">
      <aside class="console-aside">
        <el-menu :default-active="activeSection.name" class="console-menu" @select="selectSection">
          <el-menu-item v-for="section in sections" :key="section.name" :index="section.name">
            <el-icon><component :is="section.icon" /></el-icon>
            <span>{{ t(section.labelKey) }}</span>
          </el-menu-item>
        </el-menu>
      </aside>
      <main class="console-main">
        <PlatformPageHeader
          :title="t(activeSection.labelKey)"
          :description="t(activeSection.descriptionKey)"
          :actions="pageActions?.actions"
        />
        <div class="console-page platform-page-gutter">
          <SuperAdminIdentityPlugins
            v-if="activeSection.name === 'identity-plugins'"
            :domain-names="domainNames"
          />
          <component :is="activeSection.component" v-else />
        </div>
      </main>
    </div>
  </div>
</template>

<style scoped>
.super-admin-console {
  height: 100vh;
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--shell-rail-bg);
}

/* 顶栏与后台管理的 admin-header 保持同一观感 */
.console-header {
  min-height: var(--page-header-height);
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-md);
  padding: var(--spacing-md) var(--page-gutter);
  flex-wrap: wrap;
  background: var(--shell-rail-bg);
}

.header-title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: var(--font-semibold);
  color: var(--el-text-color-primary);
}

.header-right {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.user-name {
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
}

.console-body {
  flex: 1;
  min-height: 0;
  display: flex;
}

/* 左侧入口与后台管理的 admin-aside / admin-menu 保持同一观感 */
.console-aside {
  width: var(--shell-platform-rail);
  flex-shrink: 0;
  overflow: auto;
  background: var(--shell-panel-bg);
}

.console-menu {
  border-right: none;
  background: transparent;
  padding: var(--spacing-sm) 0;
}

.console-menu :deep(.el-menu-item) {
  min-height: var(--nav-row-height);
  height: auto;
  line-height: var(--nav-row-height);
  margin: 2px var(--spacing-sm);
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
}

.console-menu :deep(.el-menu-item:hover) {
  background-color: var(--shell-panel-hover);
}

.console-menu :deep(.el-menu-item.is-active) {
  background-color: var(--shell-panel-selected);
  color: var(--el-text-color-primary);
  font-weight: var(--font-semibold);
}

.console-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  overflow: auto;
  margin: 0 var(--spacing-sm) var(--spacing-sm) 0;
  border: 1px solid var(--shell-app-edge);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
}

.console-page {
  flex: 1;
  min-height: 0;
  padding-block: var(--page-content-gap) var(--spacing-xl);
}

@media (max-width: 640px) {
  .console-header {
    height: auto;
    padding: var(--spacing-md);
    flex-wrap: wrap;
  }

  .console-aside {
    width: var(--shell-platform-rail-collapsed);
  }

  .console-menu :deep(.el-menu-item) {
    justify-content: center;
    padding: 0 !important;
  }

  .console-menu :deep(.el-menu-item span) {
    display: none;
  }

  .console-page {
    padding-block: var(--spacing-md);
  }
}
</style>
