<script setup lang="ts">
import { PlatformShellLayout } from "@ontomato/platform-web";
import { useExternalApps } from "./external";

/**
 * 企业版的平台外壳：公共的平台布局，加上企业版外部应用（数据治理平台）；权限管理已由目录声明与通用外框面板自驱。
 * 品牌标识用 public/ 里的图，按页面相对路径引用，随部署前缀；深色主题用深色版。
 */
const brand = { name: "OntoPlato", logo: "./ontoplato-mark.svg" };

const external = useExternalApps();
</script>

<template>
  <PlatformShellLayout class="enterprise-branded-shell" :brand="brand" :renderers="external" />
</template>
<style scoped>
.enterprise-branded-shell :deep(.rail-brand .brand-logo) {
  max-inline-size: 22px;
  max-block-size: 22px;
}

.enterprise-branded-shell :deep(.brand-name) {
  color: transparent;
  background: var(--el-text-color-primary);
  mask: url('../../public/ontoplato-wordmark.svg') left center / contain no-repeat;
  flex: 0 0 88px;
  width: 88px;
  height: 20px;
  overflow: hidden;
}
</style>
<style>
.el-button--success.is-plain,.el-button--success.is-text,.el-button--success.is-link{color:var(--el-color-success-text)}
.el-button--success:not(.is-plain, .is-text, .is-link) {
  --el-button-text-color: var(--el-color-black);
  --el-button-hover-text-color: var(--el-color-black);
  --el-button-active-text-color: var(--el-color-black);
}
</style>
