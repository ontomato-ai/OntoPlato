<script setup>
/**
 * 语言切换入口（平台顶栏、项目顶栏、登录页共用）。
 *
 * 语义：
 * - 切换语言会调用 `setLocale`，它会把选择写入 localStorage 并整页刷新。
 *   刷新是刻意的：仓库里有大量模块级标签常量，只改 locale 无法保证全部界面重绘。
 * - 未翻译的文案会回落到简体中文原文，因此切换后界面始终可用。
 */
import { computed } from 'vue'
import { LOCALES, getActiveLocale, setLocale } from '@/i18n'

const props = defineProps({
  /** default = 顶栏图标按钮；compact = 登录页等窄场景 */
  variant: { type: String, default: 'default' },
})

const activeCode = computed(() => getActiveLocale())
const activeLocale = computed(() => LOCALES.find(item => item.code === activeCode.value) || LOCALES[0])

/** 用户 2026-09-30：极简形态下只显示"语言简称"（CN/EN…）—— 只有一个地球图标用户认不出是什么；
 *  加两个字母既最小又一眼可读（下拉里仍保留完整语言名）。 */
const LOCALE_SHORT = {
  'zh-CN': 'CN',
  'zh-TW': 'TW',
  en: 'EN',
  fr: 'FR',
  ja: 'JA',
}
const activeShort = computed(() => LOCALE_SHORT[activeCode.value] || String(activeCode.value || "").slice(0, 2).toUpperCase())

async function handleSelect({ key }) {
  if (key === activeCode.value) return
  await setLocale(key)
}

void props
</script>

<template>
  <a-dropdown
    placement="bottomRight"
    :trigger="['click']"
  >
    <button
      type="button"
      class="language-switcher"
      :class="`is-${variant}`"
      :title="$t('切换语言')"
      :aria-label="$t('切换语言')"
    >
      <!-- 用户 2026-09-30：图标由 15px 提到 **18px** —— 与左栏同排的其它图标（通知铃铛也是 18px）对齐，
           否则在左栏底部并排时"看着比旁边的小"（用户反馈"变窄后还是变小了"，其实它本来就小一号）。 -->
      <svg
        width="18"
        height="18"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        aria-hidden="true"
      >
        <circle
          cx="12"
          cy="12"
          r="9"
        />
        <path d="M3 12h18" />
        <path d="M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z" />
      </svg>
            <span
              v-if="variant === 'icon'"
              class="language-switcher-code"
            >{{ activeShort }}</span>
            <span
              v-else
              class="language-switcher-label"
            >{{ activeLocale.label }}</span>
    </button>

    <template #overlay>
      <a-menu
        :selected-keys="[activeCode]"
        @click="handleSelect"
      >
        <a-menu-item
          v-for="item in LOCALES"
          :key="item.code"
        >
          <span class="language-option">
            <span class="language-option-name">{{ item.label }}</span>
            <span class="language-option-code">{{ item.englishLabel }}</span>
          </span>
        </a-menu-item>
      </a-menu>
    </template>
  </a-dropdown>
</template>

<style scoped>
.language-switcher {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 10px;
  border: 1px solid rgba(148, 163, 184, 0.32);
  border-radius: 8px;
  background: #fff;
  color: #475569;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  transition: border-color 0.16s ease, color 0.16s ease, background 0.16s ease;
}

.language-switcher:hover {
  border-color: #4f46e5;
  color: #4338ca;
  background: #f8fafc;
}

.language-switcher.is-compact {
  height: 28px;
  padding: 0 8px;
  font-size: 12px;
}

.language-switcher-label {
  white-space: nowrap;
}

.language-option {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
}

.language-option-name {
  font-weight: 500;
}

.language-option-code {
  color: #94a3b8;
  font-size: 12px;
}
</style>

<style scoped>
/* 用户 2026-09-30：左栏底栏用的**纯图标**形态 —— 只留地球图标、隐藏文字，
   去掉边框与底色，与旁边的通知图标按钮保持一致的极简观感（点击仍弹出语言选择）。 */
.language-switcher.is-icon {
  width: 28px;
  height: 28px;
  padding: 0;
  gap: 0;
  justify-content: center;
  border-color: transparent;
  background: transparent;
  color: #64748b;
  border-radius: 6px;
}
.language-switcher.is-icon .language-switcher-label { display: none; }
/* 极简形态：图标 + 语言简称（如 CN / EN），宽度自适应、不再固定 28px */
.language-switcher.is-icon { width: auto; min-width: 44px; padding: 0 7px; gap: 5px; }
.language-switcher.is-icon .language-switcher-code {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .02em;
  line-height: 1;
}
.language-switcher.is-icon:hover {
  border-color: transparent;
  background: #f1f5f9;
  color: #334155;
}
</style>
