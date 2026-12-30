<template>
  <div class="login-page">
    <main class="login" aria-labelledby="login-title">
      <header class="login-header">
        <img class="login-brand-logo" :src="brandLogoUrl" alt="" />
        <h1 id="login-title">{{ t("signIn.login") }}</h1>
        <p>{{ loginSubtitle }}</p>
      </header>

            <div v-if="notice" class="notice-message" role="status">{{ notice }}</div>

            <div v-if="errorMessage" class="error-message" role="alert">
              <AlertTriangle :size="16" color="var(--el-color-danger)" />
              {{ errorMessage }}
            </div>

            <div v-if="domains.length" class="login-form">
              <DomainOptionsPanel
                :domains="domains"
                :loading="loading"
                @select="submit"
                @back="cancelDomainChoice"
              />
            </div>

            <form v-else class="login-form" @submit.prevent="handleLogin">
              <div class="form-group">
                <label for="login-username">{{ t("signIn.usernameLabel") }}</label>
                <input
                  id="login-username"
                  v-model="username"
                  type="text"
                  :placeholder="t('signIn.username')"
                  :aria-label="t('signIn.usernameLabel')"
                  autocomplete="username"
                  :disabled="loading"
                />
              </div>
              <div class="form-group">
                <label for="login-password">{{ t("signIn.passwordLabel") }}</label>
                <input
                  id="login-password"
                  v-model="password"
                  type="password"
                  :placeholder="t('signIn.password')"
                  :aria-label="t('signIn.passwordLabel')"
                  autocomplete="current-password"
                  :disabled="loading"
                />
              </div>

              <div v-if="passwordChangeRequired" class="form-group">
                <label for="login-new-password">{{ t("hotData.newPassword") }}</label>
                <input id="login-new-password" v-model="newPassword" type="password"
                  autocomplete="new-password" :disabled="loading" required />
              </div>
              <div v-if="captcha" class="form-group">
                <label for="login-captcha">{{ captcha.prompt }}</label>
                <img :src="captcha.image" :alt="captcha.prompt" width="166" height="48" />
                <input id="login-captcha" v-model="captchaAnswer" type="text" maxlength="6"
                  autocomplete="off" :disabled="loading" required />
              </div>

              <p v-if="remembered" class="domain-hint">
                {{ t("signIn.willEnter", { name: remembered.name }) }} ·
                <button
                  type="button"
                  class="link-button"
                  :disabled="loading"
                  @click="remembered = undefined"
                >
                  {{ t("signIn.changeDomain") }}
                </button>
              </p>

              <button type="submit" class="login-button" :disabled="loading" :aria-busy="loading">
                <span v-if="loading" class="loading-spinner" aria-hidden="true"></span>
                {{ loading ? t("signIn.loggingIn") : t("signIn.login") }}
              </button>

              <template v-if="redirectProviders.length">
                <div class="login-divider" role="separator" :aria-label="t('signIn.orOtherMethods')">
                  <span>{{ t("signIn.orOtherMethods") }}</span>
                </div>
                <div class="redirect-providers">
                  <button
                    v-for="provider in redirectProviders"
                    :key="provider.id"
                    type="button"
                    class="redirect-provider-button"
                    :disabled="loading"
                    :data-tooltip="providerDisplayName(provider)"
                    @click="openProvider(provider)"
                  >
                    <component
                      :is="providerBuiltinIcon(provider)"
                      v-if="providerBuiltinIcon(provider)"
                      :size="18"
                      aria-hidden="true"
                    />
                    <img
                      v-else-if="providerIconDataUrl(provider)"
                      class="redirect-provider-icon"
                      :src="providerIconDataUrl(provider) || undefined"
                      alt=""
                    />
                    <span class="redirect-provider-label">{{ providerButtonLabel(provider) }}</span>
                  </button>
                </div>
              </template>
            </form>
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch, type Component } from "vue";
import { AlertTriangle, Building2, Globe, Key, Lock, Shield, Users } from "lucide-vue-next";
import {
  hashQuery,
  LOGOUT_NOTICE,
  safeRedirect,
  type LoginDomain,
  type LoginFailure,
  type PublicAuthProviders,
  type PublicRedirectProvider,
} from "@ontomato/platform-auth";
import { useI18n } from "vue-i18n";
import { usePlatformAdminContext } from "../context";
import { localizedText } from "../localized-text";
import DomainOptionsPanel from "./DomainOptionsPanel.vue";
import { forgetLastDomain, getLastDomain, rememberLastDomain } from "./last-domain";
import { siteTabAppearance, useSiteBrand } from "../site-appearance";

/**
 * 平台唯一登录页（P/#/login）。多域只在凭据签发边界选择；签发成功后由平台认证按角色、许可与
 * 经校验的 redirect 整页进入落点。密码只留在本组件内存里，签发完成、退回选域前或离开时丢弃。
 */
const { auth } = usePlatformAdminContext();
const { t, locale } = useI18n();
const siteBrand = useSiteBrand();
const configuredBrandTitle = computed(() => siteTabAppearance.value.title.trim());
const loginSubtitle = computed(() => configuredBrandTitle.value || t("signIn.subtitle"));
const brandLogoUrl = computed(() => {
  const logo = siteBrand.value.logo;
  if (!logo || /^(?:data:|blob:|https?:|\/)/iu.test(logo)) return logo || new URL("./ontoplato-mark.svg", document.baseURI).href;
  return new URL(logo, document.baseURI).href;
});

const query = hashQuery(window.location.hash);
const redirect = query.get("redirect");
const notice = query.get(LOGOUT_NOTICE) === "unconfirmed" ? t("signIn.logoutUnconfirmed") : "";

const username = ref("");
const password = ref("");
const newPassword = ref("");
const passwordChangeRequired = ref(false);
const captcha = ref<{ id: string; image: string; prompt: string; domain?: LoginDomain }>();
const captchaAnswer = ref("");
watch(username, () => {
  newPassword.value = "";
  passwordChangeRequired.value = false;
  captcha.value = undefined;
  captchaAnswer.value = "";
});
const loading = ref(false);
const errorMessage = ref("");
// 非空即处于选域步骤。
const domains = ref<LoginDomain[]>([]);
// 本账号记住的上次访问域；点“更换”后清空，本次提交不带域。
const remembered = ref<LoginDomain>();
const authProviders = ref<PublicAuthProviders>({ hasPasswordPlugin: false, redirectProviders: [] });
const redirectProviders = computed(() => authProviders.value.redirectProviders);
const providersController = new AbortController();
let controller: AbortController | undefined;

const BUILTIN_PROVIDER_ICONS: Record<string, Component> = {
  shield: Shield,
  key: Key,
  building: Building2,
  globe: Globe,
  lock: Lock,
  users: Users,
};
const SAFE_ICON_DATA_URL = /^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/;
const MAX_ICON_DATA_URL_LENGTH = 45_000;

const failureText: Record<LoginFailure, string> = {
  encryptFailed: "signIn.encryptFailed",
  serverUnavailable: "signIn.serverUnavailable",
  serverError: "signIn.serverError",
  requestFailed: "signIn.loginRequestFailed",
  noResponse: "signIn.noServerResponse",
  badResponse: "signIn.serverResponseError",
  rejected: "signIn.loginFailed",
  unknown: "signIn.unknownError",
};

watch(username, (name) => {
  remembered.value = getLastDomain(name.trim());
});

onMounted(() => {
  void auth.getAuthProviders(providersController.signal).then((providers) => {
    if (!providersController.signal.aborted) authProviders.value = providers;
  }).catch(() => undefined);
});

onUnmounted(() => {
  providersController.abort();
  controller?.abort();
  password.value = "";
});

function handleLogin() {
  if (!username.value || !password.value) {
    errorMessage.value = t("signIn.loginRequire");
    return;
  }
  return submit(captcha.value?.domain ?? remembered.value);
}

function cancelDomainChoice() {
  domains.value = [];
  password.value = "";
}

function providerButtonLabel(provider: PublicRedirectProvider): string {
  return localizedText(provider.buttonLabel, locale.value, provider.id);
}

function providerDisplayName(provider: PublicRedirectProvider): string {
  return localizedText(provider.displayName, locale.value, provider.id);
}

function providerBuiltinIcon(provider: PublicRedirectProvider): Component | null {
  const icon = provider.icon;
  if (icon?.type !== "builtin") return null;
  return BUILTIN_PROVIDER_ICONS[icon.name ?? ""] ?? null;
}

function providerIconDataUrl(provider: PublicRedirectProvider): string | null {
  const icon = provider.icon;
  if (icon?.type !== "dataUrl" || typeof icon.dataUrl !== "string") return null;
  if (icon.dataUrl.length > MAX_ICON_DATA_URL_LENGTH || !SAFE_ICON_DATA_URL.test(icon.dataUrl)) return null;
  return icon.dataUrl;
}

function isSafeEntryUrl(entryUrl: string): boolean {
  return entryUrl.startsWith("/") && !entryUrl.startsWith("//");
}

function openProvider(provider: PublicRedirectProvider): void {
  if (!isSafeEntryUrl(provider.entryUrl)) return;
  const target = new URL(provider.entryUrl, window.location.origin);
  if (provider.supportsRedirectParam) {
    const safeTarget = safeRedirect(redirect, auth.pages);
    if (safeTarget) target.searchParams.set("redirect", safeTarget);
  }
  window.location.assign(`${target.pathname}${target.search}${target.hash}`);
}

async function submit(domain?: LoginDomain): Promise<void> {
  const loginCode = username.value.trim();
  controller = new AbortController();
  loading.value = true;
  errorMessage.value = "";
  try {
    const answer = captcha.value ? { captchaId: captcha.value.id, captcha: captchaAnswer.value } : undefined;
    const result = answer
      ? await auth.login(loginCode, password.value, domain?.id, controller.signal, newPassword.value || undefined, answer)
      : passwordChangeRequired.value
        ? await auth.login(loginCode, password.value, domain?.id, controller.signal, newPassword.value)
        : await auth.login(loginCode, password.value, domain?.id, controller.signal);
    if (result.status === "captchaRequired") {
      captcha.value = { id: result.id, image: result.image, prompt: result.message ?? t("signIn.loginRequire"), domain };
      captchaAnswer.value = "";
      domains.value = [];
      loading.value = false;
      return;
    }
    captcha.value = undefined;
    captchaAnswer.value = "";
    if (result.status === "passwordChangeRequired") {
      passwordChangeRequired.value = true;
      errorMessage.value = result.message ?? "";
      loading.value = false;
      return;
    }
    if (result.status === "signedIn") {
      password.value = "";
      newPassword.value = "";
      if (domain) rememberLastDomain(loginCode, domain);
      // 落点判定期间保持加载态，不先显示任何页面。
      await auth.completeSignIn(redirect, controller.signal);
      return;
    }
    if (result.status === "chooseDomain") {
      if (passwordChangeRequired.value) {
        password.value = newPassword.value;
        newPassword.value = "";
        passwordChangeRequired.value = false;
      }
      // 只有带着记住的域提交时 remembered 才有值：后端要求重新选域说明该域已失效。
      if (remembered.value) {
        forgetLastDomain(loginCode);
        remembered.value = undefined;
      }
      if (result.domains.length === 1) return submit(result.domains[0]);
      domains.value = result.domains;
      if (!result.domains.length) errorMessage.value = t("signIn.noDomains");
    } else if (result.status === "failed") {
      errorMessage.value = result.message || t(failureText[result.reason]);
    }
  } catch {
    errorMessage.value = t("signIn.loginError");
  }
  loading.value = false;
}
</script>

<style scoped>
.login-page {
  position: relative;
  --login-frame-inset: var(--spacing-sm);
  box-sizing: border-box;
  min-height: 100vh;
  min-height: 100dvh;
  display: grid;
  align-items: safe center;
  justify-items: center;
  padding: var(--spacing-2xl) var(--spacing-xl);
  background: var(--ui-canvas, var(--el-bg-color-page));
}

.login-page::before {
  content: "";
  position: absolute;
  inset: var(--login-frame-inset);
  border: 1px solid var(--ui-border, var(--el-border-color-dark));
  border-radius: var(--radius-md);
  background: linear-gradient(
    160deg,
    color-mix(in srgb, var(--el-color-primary) 11%, var(--el-bg-color)) 0%,
    color-mix(in srgb, var(--el-color-primary) 5%, var(--el-bg-color)) 50%,
    var(--el-bg-color) 100%
  );
  pointer-events: none;
}

.login {
  position: relative;
  width: min(100%, 360px);
  min-width: 0;
}

.login-header {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-sm);
  margin-bottom: var(--spacing-2xl);
  text-align: center;
}

.login-header h1 {
  margin: 0;
  font-size: var(--text-2xl);
  font-weight: var(--font-semibold);
  color: var(--el-text-color-primary);
  line-height: var(--spacing-2xl);
}

.login-header p {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-lg);
}

.domain-hint {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
}

.link-button {
  align-self: flex-start;
  padding: 0;
  border: none;
  background: none;
  color: var(--brand-link);
  font: inherit;
  cursor: pointer;
}

.link-button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.form-group input {
  width: 100%;
  height: var(--control-height-lg);
  padding: 0 var(--spacing-md);
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-sm);
  font: inherit;
  background: var(--el-bg-color);
  color: var(--el-text-color-primary);
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
  outline: none;
  box-sizing: border-box;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
}

.form-group label {
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
}

.form-group input::placeholder {
  color: var(--el-text-color-placeholder);
}

.form-group input:focus {
  border-color: var(--el-color-primary);
  box-shadow: var(--focus-ring);
}

.form-group input:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}

.form-group input:disabled {
  background: var(--el-fill-color-light);
  cursor: not-allowed;
}

.notice-message,
.error-message {
  padding: var(--spacing-sm) var(--spacing-md);
  margin-bottom: var(--spacing-lg);
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
}

.notice-message {
  background: var(--el-color-warning-light-9);
  border: 1px solid color-mix(in srgb, var(--el-color-warning) 25%, transparent);
  color: var(--el-color-warning-text);
}

.error-message {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  background: var(--el-color-danger-light-9);
  border: 1px solid color-mix(in srgb, var(--el-color-danger) 25%, transparent);
  color: var(--el-color-danger-text);
}
.error-message svg { flex-shrink: 0; }

.login-button {
  width: 100%;
  height: var(--control-height-lg);
  background: var(--el-color-primary);
  color: var(--on-primary);
  border: none;
  border-radius: var(--radius-md);
  font-family: var(--font-sans);
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  transition: background-color var(--transition-fast);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}

.login-button:hover:not(:disabled) {
  background: var(--brand-primary-hover);
}

.login-button:active:not(:disabled) {
  background: var(--el-color-primary-dark-2);
}

.login-button:disabled {
  background: var(--el-color-primary);
  color: var(--on-primary);
  cursor: progress;
}

.login-divider {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
}

.login-divider::before,
.login-divider::after {
  content: "";
  flex: 1;
  border-top: 1px solid var(--el-border-color-lighter);
}

.redirect-providers {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
}

.redirect-provider-button {
  width: 100%;
  height: var(--control-height-lg);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 0 var(--spacing-md);
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
  color: var(--el-text-color-primary);
  font-family: var(--font-sans);
  font-size: var(--text-base);
  font-weight: var(--font-medium);
  cursor: pointer;
  transition: border-color var(--transition-fast), background-color var(--transition-fast), color var(--transition-fast);
}

.redirect-provider-button:hover:not(:disabled) {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
}

.redirect-provider-button:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}

.redirect-provider-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.redirect-provider-icon {
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  object-fit: contain;
}

.redirect-provider-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.loading-spinner {
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  box-sizing: border-box;
  border: 2px solid color-mix(in srgb, currentColor 30%, transparent);
  border-top-color: currentColor;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.login-brand-logo {
  display: block;
  width: 40px;
  height: 40px;
  margin-bottom: var(--spacing-xs);
}

@media (prefers-reduced-motion: reduce) {
  .loading-spinner { animation: none; }
}
</style>
