import type { App } from "vue";
import type { Router } from "vue-router";
import {
  managerNavigation, managerRoutes, managerStandaloneRoutes,
} from "@ontomato/ontology-manager";
import {
  catalogueEntryAccess, createServiceManager, installAppHost, readRuntimeConfig, installServiceMessages, startPage, startShellPreferences,
  applicationPages,
} from "@ontomato/platform-web";
import { platformAuth } from "@enterprise/workbench-ui-enterprise";
import { currentCredential, getApiKey, getToken } from "@enterprise/platform-auth-enterprise";
import {
  createEnterpriseSession, enterpriseLocales, handleAuthFailure, installEnterprisePlatform,
} from "@enterprise/platform-admin-enterprise";
import { enterpriseExternalRenderers } from "../../edition/external-renderers";
import { installExternalApps } from "../../edition/external";
import { enterpriseProfile as profile } from "../profile";
import { enterpriseSystemConfig } from "../system-config";

export function enterpriseServicePages(app: App, router: Router) {
  const auth = platformAuth();
  const preferences = startShellPreferences(profile);
  const i18n = installServiceMessages(profile, enterpriseLocales);
  const token = getToken();
  const key = getApiKey();
  const credential = token ? { type: "token", token } as const : key ? { type: "apiKey", apiKey: key } as const : null;
  const credentialValue = currentCredential();
  const session = createEnterpriseSession({
    auth, ...readRuntimeConfig(), credential, credentialValue, i18n, locale: () => preferences.locale.value,
  });
  const onAuthFailure = (status: 401) => handleAuthFailure(auth, credentialValue!, status);
  const manager = credential ? createServiceManager({ profile, preferences, i18n, credential, onAuthFailure }) : null;
  manager?.install(app);
  installAppHost({ credential, preferences, router, onAuthFailure });
  const navigation = manager ? managerNavigation() : { groups: [], pages: [] };
  // The edition's external applications are part of the platform rail; their addresses are signed by this service.
  installExternalApps(enterpriseExternalRenderers(session.api, (key: string) => i18n.global.t(key)));
  return installEnterprisePlatform(app, router, {
    auth, session, preferences, home: startPage(), systemConfig: enterpriseSystemConfig, entryAccess: catalogueEntryAccess(),
    themeProperties: profile.presentation.themeProperties,
    ontology: { ...navigation, pages: [...navigation.pages, ...applicationPages],
      routes: managerRoutes(), standalone: managerStandaloneRoutes() },
  });
}
