<template>
  <div class="auth-callback">
    <div class="auth-callback-card">
      <div v-if="state === 'verifying'" class="auth-callback-status">
        <span class="loading-spinner"></span>
        {{ t("signIn.loggingIn") }}
      </div>
      <div v-else-if="state === 'chooseDomain'" class="auth-callback-status auth-callback-domain-choice">
        <DomainOptionsPanel
          :domains="domains"
          :loading="exchanging"
          @select="completeDomainSelection"
          @back="backToLogin"
        />
      </div>
      <div v-else class="auth-callback-status auth-callback-failed" role="alert">
        <span>{{ errorMessage }}</span>
        <button class="auth-callback-back" @click="goLogin">{{ t("signIn.login") }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import {
  hashQuery,
  replaceDocument,
  safeRedirect,
  type LoginDomain,
} from "@ontomato/platform-auth";
import { useI18n } from "vue-i18n";
import { usePlatformAdminContext } from "../context";
import DomainOptionsPanel from "./DomainOptionsPanel.vue";

/**
 * 既有外部认证回调（P/#/auth/callback）：一次性票据只兑换一次，兑换结束后从地址移除票据，
 * 成功走与密码登录相同的身份发布与落点；失败只给登录入口，不保存任何登录态。地址上的 tk/token 从不当作身份。
 */
const { auth } = usePlatformAdminContext();
const { t } = useI18n();

const state = ref<"verifying" | "chooseDomain" | "failed">("verifying");
const errorMessage = ref("");
const domains = ref<LoginDomain[]>([]);
const selectionTicket = ref("");
const exchanging = ref(false);
const query = hashQuery(window.location.hash);
const rawRedirect = query.get("redirect");
const redirect = safeRedirect(rawRedirect, auth.pages) ??
  (rawRedirect && /^\/(?:chat|analysis|admin|graph|observe)(?:[/?]|$)/.test(rawRedirect)
    ? safeRedirect(auth.pages.root + "#" + rawRedirect, auth.pages)
    : null);
let active = true;
const exchange = new AbortController();

const ERROR_TEXT_KEYS: Record<string, string> = {
  ACCOUNT_NOT_FOUND: "signIn.errorAccountNotFound",
  ACCOUNT_DISABLED: "signIn.errorAccountDisabled",
  BUILTIN_ACCOUNT_FORBIDDEN: "signIn.errorBuiltinAccountForbidden",
  NO_AVAILABLE_DOMAIN: "signIn.errorNoAvailableDomain",
  DOMAIN_NOT_AUTHORIZED: "signIn.errorDomainNotAuthorized",
  CAPABILITY_DISABLED: "signIn.errorCapabilityDisabled",
  UPSTREAM_UNAVAILABLE: "signIn.errorUpstreamUnavailable",
  PLUGIN_CALL_FAILED: "signIn.errorUpstreamUnavailable",
  PLUGIN_TIMEOUT: "signIn.errorUpstreamUnavailable",
  PLUGIN_BUSY: "signIn.errorUpstreamUnavailable",
};

onUnmounted(() => {
  active = false;
  exchange.abort();
});

/** 只保留安全的 redirect，移除一次性票据与错误码；不触发 hashchange，也不新增历史项。 */
function removeTicket(): void {
  const kept = new URLSearchParams();
  if (redirect) kept.set("redirect", redirect);
  const text = kept.toString();
  const { pathname, search } = window.location;
  window.history.replaceState(null, "", `${pathname}${search}#/auth/callback${text ? `?${text}` : ""}`);
}

function goLogin(): void {
  selectionTicket.value = "";
  replaceDocument(auth.loginUrl(redirect));
}

function backToLogin(): void {
  selectionTicket.value = "";
  goLogin();
}

async function completeDomainSelection(domain: LoginDomain): Promise<void> {
  const ticket = selectionTicket.value;
  if (!ticket || exchanging.value) return;
  exchanging.value = true;
  try {
    const result = await auth.loginWithTicket(ticket, domain.id, exchange.signal);
    // 离开页面后的迟到结果不写状态、不导航（凭据写入本身已在兑换内按中止拦截）。
    if (!active) return;
    if (result.status === "signedIn") {
      selectionTicket.value = "";
      await auth.completeSignIn(redirect, exchange.signal);
      return;
    }
    selectionTicket.value = "";
    state.value = "failed";
    errorMessage.value = (result.status === "failed" && result.message) || t("signIn.loginFailed");
  } catch {
    if (!active) return;
    selectionTicket.value = "";
    state.value = "failed";
    errorMessage.value = t("signIn.loginFailed");
  } finally {
    if (active) exchanging.value = false;
  }
}

onMounted(async () => {
  if (query.has("errorCode")) {
    removeTicket();
    state.value = "failed";
    errorMessage.value = t(ERROR_TEXT_KEYS[query.get("errorCode") ?? ""] ?? "signIn.loginFailed");
    return;
  }

  // 票据重复出现不符合提交 {ticket} 的单字符串契约，直接判失败。
  const tickets = query.getAll("ticket");
  if (tickets.length !== 1 || !tickets[0]) {
    removeTicket();
    state.value = "failed";
    errorMessage.value = t("signIn.loginFailed");
    return;
  }

  const ticket = tickets[0];
  removeTicket();
  try {
    const result = await auth.loginWithTicket(ticket, exchange.signal);
    // 离开页面后的迟到结果不写状态、不导航（凭据写入本身已在兑换内按中止拦截）。
    if (!active) return;
    if (result.status === "signedIn") {
      await auth.completeSignIn(redirect, exchange.signal);
      return;
    }
    if (result.status === "chooseDomain" && result.selectionTicket && result.domains.length) {
      domains.value = result.domains;
      selectionTicket.value = result.selectionTicket;
      state.value = "chooseDomain";
      return;
    }
    state.value = "failed";
    errorMessage.value = result.status === "chooseDomain"
      ? t("signIn.noDomains")
      : (result.status === "failed" && result.message) || t("signIn.loginFailed");
  } catch {
    if (!active) return;
    state.value = "failed";
    errorMessage.value = t("signIn.loginFailed");
  }
});
</script>

<style scoped>
.auth-callback {
  box-sizing: border-box;
  min-height: 100vh;
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: var(--spacing-xl);
  background: var(--el-bg-color);
}

.auth-callback-card {
  width: min(100%, 360px);
  overflow-wrap: anywhere;
  text-align: center;
}

.auth-callback-status {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-sm);
  font-size: var(--text-base);
  color: var(--el-text-color-primary);
}

.auth-callback-failed {
  flex-direction: column;
  color: var(--el-color-danger-text);
}

.auth-callback-domain-choice {
  width: 100%;
  flex-direction: column;
  align-items: stretch;
  text-align: left;
}

.auth-callback-back {
  margin-top: var(--spacing-sm);
  height: var(--control-height-lg);
  padding: 0 var(--spacing-xl);
  background: var(--el-color-primary);
  color: var(--on-primary);
  border: none;
  border-radius: var(--radius-md);
  font: inherit;
  font-weight: var(--font-semibold);
  cursor: pointer;
}

.auth-callback-back:hover {
  background: var(--brand-primary-hover);
}

.loading-spinner {
  width: 20px;
  height: 20px;
  border: 2px solid var(--el-border-color-lighter);
  border-top-color: var(--el-color-primary);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .loading-spinner { animation: none; }
}
</style>
