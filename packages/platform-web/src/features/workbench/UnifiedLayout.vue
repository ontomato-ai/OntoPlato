<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, type Component } from "vue";
import { getApiKey, getToken, isAuthenticated, platformAuth } from "@ontomato/platform-core/auth";
import BusinessWorkbench from "./components/BusinessWorkbench.vue";
import { useSiteBrand } from "@ontomato/platform-admin";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { PageLoadingPlaceholder } from "@ontomato/platform-shell";

/**
 * 工作台：恢复登录态，中间挂业务工作台。
 *
 * 账号、语言、主题与退出都在平台侧栏的账号菜单里，这里不再画；登录在本体管理器的统一登录页完成，未登录由守卫
 * 整页送去登录页，这里只恢复已有身份。
 */
const props = defineProps<{ conversationPanel?: Component }>();
const siteBrand = useSiteBrand();

/** 登录态确认后才挂载工作台，未认证账号被分流时不先发出域内请求。 */
const authenticated = ref(false);

/**
 * 恢复已有身份：有凭据时向服务端校验，明确无效才走失效出口，
 * 网络或服务端异常保留身份（随后的业务请求自行报错）。
 */
const checkAuth = async (stillCurrent: () => boolean) => {
  if (!isAuthenticated()) {
    platformAuth().requireLogin();
    return;
  } else {
    const verifyingCredential = getToken() || getApiKey();
    const verdict = await platformAuth().verifySession();
    if (!stillCurrent() || verifyingCredential !== (getToken() || getApiKey())) return;
    if (verdict === "invalid") {
      platformAuth().expire(verifyingCredential);
      return;
    }
  }
  if (stillCurrent()) authenticated.value = true;
};

let current = true;
onMounted(() => {
  void checkAuth(() => current);
});
onBeforeUnmount(() => {
  current = false;
});
</script>

<template>
  <PageLoadingPlaceholder v-if="!authenticated" :label="workbenchI18n().global.t('common.loading')" />
  <BusinessWorkbench
    v-else
    :conversation-panel="props.conversationPanel"
    :default-logo="siteBrand.logo"
    :default-brand-name="siteBrand.name"
  />
</template>
