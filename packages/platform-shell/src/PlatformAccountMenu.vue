<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from "vue";
import { Check, ChevronLeft, ChevronRight, KeyRound, Languages, LogOut, Moon, Sun } from "lucide-vue-next";
import type { PlatformAccount, PlatformPreferences, PlatformShellLabels } from "./types";

/**
 * The account menu at the foot of the platform rail: language submenu, theme, the account's API keys, sign out. It
 * replaces the account rows the two applications used to draw in their own sidebars.
 */
const props = defineProps<{
  /** Null in an edition without sign-in: the menu then holds the theme and language only. */
  account: PlatformAccount | null;
  preferences: PlatformPreferences;
  labels: PlatformShellLabels;
  /** The name of each supported language in its own terms; the account menu lists the languages by name. */
  localeNames?: Readonly<Record<string, string>>;
}>();

const emit = defineEmits<{ close: [] }>();

const menuRoot = ref<HTMLElement | null>(null);
const languageTrigger = ref<HTMLButtonElement | null>(null);
const languageSubmenu = ref<HTMLElement | null>(null);
const languageOpen = ref(false);
let closeLanguageTimer: ReturnType<typeof setTimeout> | null = null;

function isElementRtl(el: HTMLElement | null): boolean {
  if (el) {
    const explicitDir = el.closest("[dir]")?.getAttribute("dir")?.toLowerCase();
    if (explicitDir === "rtl") return true;
    if (explicitDir === "ltr") return false;
    if (getComputedStyle(el).direction === "rtl") return true;
  }
  return typeof document !== "undefined" && document.documentElement.dir.toLowerCase() === "rtl";
}

const rtl = computed(() => {
  void props.preferences.locale;
  return isElementRtl(menuRoot.value);
});

function cancelLanguageClose() {
  if (closeLanguageTimer !== null) {
    clearTimeout(closeLanguageTimer);
    closeLanguageTimer = null;
  }
}

function openLanguageMenu(focusItem = false) {
  cancelLanguageClose();
  languageOpen.value = true;
  if (focusItem) {
    void nextTick(() => {
      const submenu = languageSubmenu.value;
      const target = submenu?.querySelector<HTMLButtonElement>('[role="menuitemradio"][aria-checked="true"]')
        ?? submenu?.querySelector<HTMLButtonElement>('[role="menuitemradio"]');
      target?.focus();
    });
  }
}

function closeLanguageMenu(restoreFocus = false) {
  cancelLanguageClose();
  languageOpen.value = false;
  if (restoreFocus) {
    languageTrigger.value?.focus();
  }
}

function scheduleLanguageClose() {
  cancelLanguageClose();
  closeLanguageTimer = setTimeout(() => {
    languageOpen.value = false;
    closeLanguageTimer = null;
  }, 120);
}

function toggleLanguageMenu() {
  cancelLanguageClose();
  languageOpen.value = !languageOpen.value;
}

function onLanguageTriggerKeydown(event: KeyboardEvent) {
  const isRtl = isElementRtl(menuRoot.value);
  const openKey = isRtl ? "ArrowLeft" : "ArrowRight";
  const closeKey = isRtl ? "ArrowRight" : "ArrowLeft";
  if (event.key === openKey) {
    event.preventDefault();
    openLanguageMenu(true);
  } else if (event.key === closeKey) {
    event.preventDefault();
    closeLanguageMenu();
  }
}

function onLanguageSubmenuKeydown(event: KeyboardEvent) {
  const closeKey = isElementRtl(menuRoot.value) ? "ArrowRight" : "ArrowLeft";
  if (event.key === "Escape" || event.key === closeKey) {
    event.preventDefault();
    event.stopPropagation();
    closeLanguageMenu(true);
    return;
  }
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  const items = [...(languageSubmenu.value?.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]') ?? [])];
  if (items.length === 0) return;
  event.preventDefault();
  const current = items.indexOf(document.activeElement as HTMLButtonElement);
  const next = event.key === "Home"
    ? 0
    : event.key === "End"
      ? items.length - 1
      : event.key === "ArrowDown"
        ? (current < 0 ? 0 : (current + 1) % items.length)
        : (current < 0 ? items.length - 1 : (current - 1 + items.length) % items.length);
  items[next]?.focus();
}

function chooseLocale(locale: string) {
  props.preferences.setLocale(locale);
  closeLanguageMenu();
  emit("close");
}
function chooseTheme() {
  closeLanguageMenu();
  props.preferences.setTheme(props.preferences.theme === "dark" ? "light" : "dark");
}
/** The host owns the API keys dialog, like signing out; the menu only closes. */
function openApiKeys() {
  closeLanguageMenu();
  props.account?.openApiKeys?.();
  emit("close");
}
/** Signing out is the account's own action; the menu only reports that it is closing. */
function signOut() {
  closeLanguageMenu();
  props.account?.signOut();
  emit("close");
}

onBeforeUnmount(cancelLanguageClose);
</script>

<template>
  <div ref="menuRoot" class="platform-account-menu" role="menu" @keydown.escape="emit('close')">
    <div
      v-if="preferences.locales.length > 1"
      class="menu-submenu-wrap"
      @mouseenter="openLanguageMenu()"
      @mouseleave="scheduleLanguageClose"
    >
      <button
        ref="languageTrigger"
        type="button"
        role="menuitem"
        class="menu-row menu-submenu-trigger"
        :class="{ active: languageOpen }"
        aria-haspopup="menu"
        :aria-expanded="languageOpen"
        @click="toggleLanguageMenu"
        @keydown="onLanguageTriggerKeydown"
      >
        <Languages :size="15" aria-hidden="true" />
        <span>{{ labels.language }}</span>
        <ChevronLeft v-if="rtl" :size="14" class="menu-chevron" data-direction="rtl" aria-hidden="true" />
        <ChevronRight v-else :size="14" class="menu-chevron" data-direction="ltr" aria-hidden="true" />
      </button>
      <div
        v-if="languageOpen"
        ref="languageSubmenu"
        class="account-submenu"
        role="menu"
        :aria-label="labels.language"
        @mouseenter="openLanguageMenu()"
        @mouseleave="scheduleLanguageClose"
        @keydown="onLanguageSubmenuKeydown"
      >
        <button
          v-for="locale in preferences.locales"
          :key="locale"
          type="button"
          role="menuitemradio"
          class="menu-row"
          :aria-checked="preferences.locale === locale"
          @click="chooseLocale(locale)"
        >
          <span>{{ localeNames?.[locale] ?? locale }}</span>
          <Check v-if="preferences.locale === locale" :size="15" class="menu-check" aria-hidden="true" />
        </button>
      </div>
    </div>
    <button type="button" role="menuitem" class="menu-row" @mouseenter="closeLanguageMenu()" @click="chooseTheme">
      <Sun v-if="preferences.theme === 'dark'" :size="15" aria-hidden="true" />
      <Moon v-else :size="15" aria-hidden="true" />
      <span>{{ preferences.theme === 'dark' ? labels.theme.light : labels.theme.dark }}</span>
    </button>
    <button
      v-if="account?.openApiKeys"
      type="button"
      role="menuitem"
      class="menu-row"
      @mouseenter="closeLanguageMenu()"
      @click="openApiKeys"
    >
      <KeyRound :size="15" aria-hidden="true" />
      <span>{{ labels.apiKeys }}</span>
    </button>
    <button v-if="account" type="button" role="menuitem" class="menu-row" @mouseenter="closeLanguageMenu()" @click="signOut">
      <LogOut :size="15" aria-hidden="true" />
      <span>{{ labels.signOut }}</span>
    </button>
  </div>
</template>

<style scoped>
.platform-account-menu {
  position: relative;
  min-width: 180px;
  margin: 0;
  padding: 4px;
  border-radius: var(--radius-md);
  background: var(--el-bg-color-overlay);
  box-shadow: var(--elevation-overlay);
}
.menu-submenu-wrap {
  position: relative;
}
.menu-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: var(--nav-row-height);
  padding: 0 8px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--el-text-color-regular);
  font: inherit;
  text-align: start;
  cursor: pointer;
}
.menu-row:hover,
.menu-row.active {
  background: var(--el-fill-color-light);
  color: var(--el-text-color-primary);
}
.menu-row span {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.menu-chevron {
  flex-shrink: 0;
  color: var(--el-text-color-secondary);
}
.account-submenu {
  position: absolute;
  inset-inline-start: calc(100% + 6px);
  inset-block-end: -4px;
  z-index: 40;
  min-width: 168px;
  max-height: min(360px, calc(100vh - 24px));
  overflow-y: auto;
  padding: 4px;
  border-radius: var(--radius-md);
  background: var(--el-bg-color-overlay);
  box-shadow: var(--elevation-overlay);
}
/* Invisible hover bridge spanning the gap between the primary menu and language submenu. */
.account-submenu::before {
  content: "";
  position: absolute;
  inset-block: 0;
  inset-inline-start: -10px;
  width: 10px;
}
.menu-check {
  flex-shrink: 0;
  color: var(--el-color-primary);
}
</style>
