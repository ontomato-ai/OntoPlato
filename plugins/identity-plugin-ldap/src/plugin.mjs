import { defineIdentityPlugin } from "@ontomato/identity-plugin-sdk";
import { authenticateLdapUser } from "./ldap-client.mjs";

export function createStandardLdapPlugin(env = process.env) {
  const id = (env.PLUGIN_ID || "standard-ldap").trim();
  const ldapConfig = {
    url: (env.LDAP_URL || "").trim(),
    userDnTemplate: (env.LDAP_USER_DN || "").trim(),
    searchBase: (env.LDAP_SEARCH_BASE || "").trim(),
    searchFilter: (env.LDAP_SEARCH_FILTER || "").trim(),
    bindDn: (env.LDAP_BIND_DN || "").trim(),
    bindPassword: env.LDAP_BIND_PASSWORD || "",
    displayNameAttr: (env.LDAP_DISPLAY_NAME_ATTR || "cn").trim(),
    emailAttr: (env.LDAP_EMAIL_ATTR || "mail").trim(),
    timeoutMs: Number(env.LDAP_TIMEOUT_MS || 5000),
    rejectUnauthorized: env.LDAP_TLS_REJECT_UNAUTHORIZED !== "false",
  };

  if (!ldapConfig.url) {
    throw new Error("LDAP_URL environment variable is required");
  }
  if (!ldapConfig.userDnTemplate && !(ldapConfig.searchBase && ldapConfig.searchFilter)) {
    throw new Error("Either LDAP_USER_DN or LDAP_SEARCH_BASE + LDAP_SEARCH_FILTER is required");
  }

  return defineIdentityPlugin({
    id,
    pluginVersion: "1.0.0",
    displayName: {
      "zh-CN": (env.PLUGIN_DISPLAY_NAME_ZH || "企业 LDAP 认证").trim(),
      en: (env.PLUGIN_DISPLAY_NAME_EN || "Enterprise LDAP").trim(),
    },
    icon: { type: "builtin", name: "key" },
    async authenticatePassword({ username, password }) {
      return authenticateLdapUser(ldapConfig, username, password);
    },
  });
}
