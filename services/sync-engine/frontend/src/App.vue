<script setup>
/**
 * 插件根组件（2026-10-11 补主题层）：
 * - `theme.token.colorPrimary` = 系统规范色 `--color-accent`（#4F46E5，靛青紫蓝）。
 *   此前不设 token，antd 组件全部回落 antd 默认蓝（1677ff），与主系统不一致。
 * - locale 固定 zh-CN：插件自身文案都是中文，不挂 locale 时 antd 内置文案
 *   （分页、暂无数据、日期选择）会显示英文。
 */
import zhCN from 'ant-design-vue/es/locale/zh_CN'

const systemTheme = {
  token: {
    colorPrimary: '#4F46E5',
    colorInfo: '#4F46E5',
    colorLink: '#4338CA',
    colorLinkHover: '#3730A3',
    borderRadius: 6,
  },
}
</script>

<template>
  <!-- 两字按钮（取消/刷新…）不要被 antd 自动插入空格：与「开始同步」等按钮保持一致。 -->
  <a-config-provider
    :auto-insert-space-in-button="false"
    :locale="zhCN"
    :theme="systemTheme"
  >
    <router-view />
  </a-config-provider>
</template>
