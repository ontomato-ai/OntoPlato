<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, provide, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { HOME_PREFERENCES_CHANGED, readConversationAgents, readHomeState, saveFavorites } from "./features/home/api";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import {
  confirmDanger,
  pageAdmissionKey,
  platformApplicationNameKey,
  pilotPageKey,
  platformPageAccessKey,
  provideApplicationFrame,
  provideApplicationTheme,
  providePageActions,
  provideUnsavedChanges,
  type PilotPageRegistry,
} from "@ontomato/platform-shell";
import { usePlatformHost, useSiteBrand, type PlatformPage } from "@ontomato/platform-admin";
import PlatformLayout from "./PlatformLayout.vue";
import { localeAutonyms } from "./locale-names";
import type { PlatformShownPage } from "./PlatformLayout.vue";
import { appDeclarations } from "./partition";
import { catalogPartition, type NativeLayout } from "./native-layouts";
import type { PlatformBrand } from "@ontomato/platform-shell";
import { agentOpenAddress, allowsStandalone, isPanelApplication } from "@ontomato/contracts/platform-identity";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { builtinApplicationForPath, panelEntryApplication, resetApplicationCatalog, useApplicationCatalog } from "./catalog";
import { ApiRequestError, nodeApiRequest } from "@ontomato/platform-core";
import { resolveApplicationEntry } from "@ontomato/panel-runtime";
import { serveOpenedEntry } from "./panel-entries";
import { appAt } from "./apps";
import { pilotPageResolver as resolvePilotPages } from "./pilot-pages";
import { providePlatformPageCounter } from "./page-counter";
import { createRecentVisitReporter, recentDestination } from "./recent-work";
import { openApplicationKey, platformApplicationsKey, platformBrandKey, type PlatformAppDeclaration } from "./apps";
import { useApplicationOpening } from "./application-opening";
import { installPanelApplicationOpener } from "./panel-navigate";
import { agentBuilderShortcut, reorderFavorites, type RailAgent } from "./application-shortcuts";
import { conversationAgentKey, createConversationAgentChannel } from "./conversation-agent";
import type { HomeItemRef } from "@ontomato/contracts/platform-home";

/**
 * The platform's one shell around the router: the rail, the current application's column and the page area, with the
 * platform's host supplying the language, theme and account.
 *
 * It reads the navigation the host publishes rather than keeping a list of its own, so the column, the page header and
 * the router guard all come from the same pages and the same permission codes.
 */
const props = defineProps<{
  /** Edition-owned page layouts and link launchers; the catalog owns application metadata. */
  renderers?: Record<string, NativeLayout>;
  /** The edition's mark; its name defaults to the platform's service name. */
  brand?: Omit<PlatformBrand, "name"> & { name?: string };
  /** Edition-owned native readers that can open beside a conversation. */
  conversationPages?: PilotPageRegistry;
}>();

const host = usePlatformHost();
const siteBrand = useSiteBrand();
const { t } = useI18n();
const route = useRoute();
const router = useRouter();

const catalog = useApplicationCatalog();
/** The reader's favorites and the domain's defaults, as last read or as last confirmed by a save. */
const favorites = ref<HomeItemRef[] | null>(null);
const railDefaults = ref<HomeItemRef[]>([]);
let confirmedFavorites: HomeItemRef[] = [];
let favoritesSaveSeq = 0;
const shortcutReadError = ref<string | null>(null);
/** The agents the conversation application offers the reader; the rail names those the defaults or favorites list. */
const railAgents = ref<RailAgent[]>([]);
const agentsReadError = ref<string | null>(null);
let agentsReadSeq = 0;

async function readShortcuts() {
  const readSeq = favoritesSaveSeq;
  try {
    const home = await readHomeState();
    railDefaults.value = home.railDefaults;
    if (readSeq === favoritesSaveSeq) {
      confirmedFavorites = home.favorites;
      favorites.value = home.favorites;
    }
    shortcutReadError.value = null;
  } catch (error) {
    console.error(error);
    if (favorites.value === null) {
      shortcutReadError.value = (error instanceof Error ? error.message : String(error)).trim();
    }
  }
}

/**
 * The application the conversation route belongs to, when the reader may open that conversation: its agents are the ones
 * the rail can show, and a reader who may not open it gets no agent rows.
 */
const conversationApplicationId = computed(() =>
  host.access.canEnter(platformRoutes.chat.path) ? appAt(declarations.value, platformRoutes.chat.path)?.id ?? null : null);
async function readAgents() {
  const seq = ++agentsReadSeq;
  const applicationId = conversationApplicationId.value;
  if (!applicationId) {
    railAgents.value = [];
    agentsReadError.value = null;
    return;
  }
  try {
    const agents = await readConversationAgents(applicationId);
    if (seq !== agentsReadSeq) return;
    railAgents.value = agents.filter(agent => agent.enabled).map(agent => {
      // Where the agent opens and whether it may open standalone follow its own application, as everywhere else.
      const application = catalog.mergedApplications.value.find(app => app.id === agent.applicationId) ?? null;
      return {
        id: agent.id,
        name: agent.name,
        icon: agent.icon,
        ...(application && allowsStandalone(application)
          ? { standaloneAddress: agentOpenAddress({ id: agent.id, applicationId: agent.applicationId }, application) }
          : {}),
      };
    });
    agentsReadError.value = null;
  } catch (error) {
    if (seq !== agentsReadSeq) return;
    console.error(error);
    agentsReadError.value = (error instanceof Error ? error.message : String(error)).trim();
  }
}

/**
 * Writes the reader's whole favorites list after a rail edit. A later edit builds on the optimistic list of the one
 * before it, so a second drag, pin or unpin before the first save returns does not lose the first change.
 */
async function writeRailFavorites(next: HomeItemRef[]) {
  const seq = ++favoritesSaveSeq;
  favorites.value = next;
  try {
    const saved = await saveFavorites(next);
    if (seq !== favoritesSaveSeq) return;
    confirmedFavorites = saved;
    favorites.value = saved;
  } catch (error) {
    console.error(error);
    if (seq !== favoritesSaveSeq) return;
    favorites.value = confirmedFavorites;
    const reason = (error instanceof Error ? error.message : String(error)).trim();
    ElMessage.error(reason || t("platform.dataUnreachable"));
  }
}

/** The reader dragged their own favorites of one kind into a new order. */
async function reorderRailFavorites(kind: HomeItemRef["kind"], ids: string[]) {
  await writeRailFavorites(reorderFavorites(favorites.value ?? confirmedFavorites, kind, ids));
}

const sameFavorite = (left: HomeItemRef, right: HomeItemRef) => left.kind === right.kind && left.id === right.id;

/** Pins a temporary row by appending it to the same favorites the home and the application gallery show. */
async function pinRailFavorite(item: HomeItemRef) {
  const current = favorites.value ?? confirmedFavorites;
  if (current.some(existing => sameFavorite(existing, item))) return;
  await writeRailFavorites([...current, item]);
}

/** Unpins a personal row by removing it from the same favorites; the row becomes temporary while it is still open. */
async function unpinRailFavorite(item: HomeItemRef) {
  const current = favorites.value ?? confirmedFavorites;
  if (!current.some(existing => sameFavorite(existing, item))) return;
  await writeRailFavorites(current.filter(existing => !sameFavorite(existing, item)));
}

const shortcutReadFailure = computed(() => {
  const reason = shortcutReadError.value ?? agentsReadError.value;
  return reason === null ? undefined : {
    reason: reason || t("platform.dataUnreachable"),
    label: `${t("home.favorites")} · ${t("common.retry")}`,
    retry: () => {
      void readShortcuts();
      void readAgents();
    },
  };
});

/** The conversation on the page reports the agent it talks to, so the rail can mark it. */
const conversationAgents = createConversationAgentChannel();
provide(conversationAgentKey, conversationAgents.channel);
const railVisible = ref(false);
let railDataLoaded = false;
function loadRailData() {
  if (railDataLoaded) return;
  railDataLoaded = true;
  void host.access.load();
  void readShortcuts();
  void catalog.ensureCatalog();
}
watch(railVisible, (visible) => {
  if (visible) loadRailData();
});
function onHomePreferencesChanged() {
  if (railVisible.value) void readShortcuts();
}
onMounted(() => { window.addEventListener(HOME_PREFERENCES_CHANGED, onHomePreferencesChanged); });
onBeforeUnmount(() => {
  window.removeEventListener(HOME_PREFERENCES_CHANGED, onHomePreferencesChanged);
  resetApplicationCatalog();
});
// The home and application gallery list every application, so entering them ensures the catalog; returning to home refreshes it.
watch(
  () => route.path === platformRoutes.home.path || route.path === platformRoutes.applicationGallery.path,
  (needsCatalog) => { if (needsCatalog) void catalog.ensureCatalog(); },
  { immediate: true },
);
watch(() => route.path === platformRoutes.home.path, (home) => { if (home) void catalog.refresh(); });
/** The rail's placeholders stand in for a list it does not have yet; a later read keeps the rows it shows. */
const railLoading = computed(() => catalog.loading.value && catalog.applications.value.length === 0);
/** Whether the shown application draws its own frame in its area (its page writes it). */
const appFramed = provideApplicationFrame();
const partition = computed(() => catalogPartition(catalog.mergedApplications.value, host.preferences.locale.value, props.renderers));

const declarations = computed<PlatformAppDeclaration[]>(() =>
  appDeclarations(host.navigation.value, host.access, partition.value, (key) => t(key)),
);
/**
 * Single shell-level reload for every server-supplied resource whose payload depends on the active UI locale
 * (navigation catalog, cached application entry tables, and rail agents). Home shortcuts hold ID references only.
 */
function refreshLocalizedShellData() {
  const tasks: Promise<unknown>[] = [catalog.refreshLoaded()];
  if (railVisible.value) {
    tasks.push(readAgents());
  }
  return Promise.all(tasks);
}
watch(
  () => host.preferences.locale.value,
  (next, previous) => {
    if (previous !== undefined && next !== previous) {
      void refreshLocalizedShellData();
    }
  },
);
watch([railVisible, conversationApplicationId], ([visible]) => {
  if (visible) void readAgents();
});
// Static native routes opened standalone without the rail still need their owning application summary to verify `allowStandalone`.
watch(
  [railVisible, () => route.path, () => Boolean(appAt(declarations.value, route.path))],
  ([visible, path, hasApp]) => {
    if (visible || hasApp || path.startsWith("/applications/")) return;
    void catalog.ensureCatalog();
  },
  { immediate: true, flush: "post" },
);
// Ensure any cross-application built-in whose panel entries appear inside the active application's menu (for example,
// permissions entries shown under ontology governance) has its entry table loaded on demand.
watch(
  [() => route.path, () => partition.value],
  async ([path, parts]) => {
    const active = appAt(declarations.value, path);
    const activePart = active ? parts.find((part) => part.id === active.id) : null;
    const sectionPaths = activePart?.sections.flatMap(section => "paths" in section ? section.paths : []) ?? [];
    const owners = new Set(sectionPaths.flatMap(entryPath => {
      const owner = builtinApplicationForPath(entryPath);
      return owner && owner.panelUses === undefined ? [owner.id] : [];
    }));
    await Promise.all([...owners].map(id => catalog.ensureApplication(id)));
  },
  { immediate: true },
);
const agentBuilder = computed(() => agentBuilderShortcut(
  declarations.value,
  host.access.canEnter(platformRoutes.agents.path),
  t("platform.agentBuilder"),
));
// The synthesized agent builder heads the builders, ahead of the catalog's.
const railDeclarations = computed(() => agentBuilder.value ? [agentBuilder.value, ...declarations.value] : declarations.value);

/** The page the navigation names for this address; a screen of a page (a detail) names the page it belongs to. */
function pageAt(path: string): PlatformPage | undefined {
  return host.navigation.value.pages.find((page) => page.path === route.meta.page) ??
    host.navigation.value.pages.find((page) => page.path === path);
}

const shownPage = computed<PlatformShownPage | null>(() => {
  const page = pageAt(route.path);
  if (!page) return null;
  return {
    title: t(page.titleKey),
    description: page.descriptionKey ? t(page.descriptionKey) : null,
    ownHeader: route.meta.ownHeader === true || page.ownHeader === true,
  };
});

/** The account in the rail's menu (name, sign-out, own API keys); null in an edition without sign-in. */
const account = computed(
  () =>
    host.account && {
      userName: host.account.userName,
      signOut: host.account.signOut,
      openApiKeys: host.account.openApiKeys,
      openShareLinks: host.account.openShareLinks,
    }
);

const preferences = computed(() => ({
  locales: host.preferences.locales,
  locale: host.preferences.locale.value,
  setLocale: host.preferences.setLocale,
  theme: host.preferences.theme.value,
  setTheme: host.preferences.setTheme,
}));

const labels = computed(() => ({
  more: t("common.more"),
  collapse: t("common.collapse"),
  expandRail: t("platform.expandRail"),
  collapseRail: t("platform.collapseRail"),
  applications: t("platform.apps"),
  home: t("ontology.productHomeTitle"),
  builtApplication: t("platform.builtApplication"),
  brand: siteBrand.value.name,
  account: t("platform.account"),
  language: t("platform.language"),
  theme: { light: t("platform.themeLight"), dark: t("platform.themeDark") },
  apiKeys: t("apiKeys.title"),
  signOut: t("platform.signOut"),
  opensInNewTab: t("platform.openInNewTab"),
  openStandalone: t("platform.openStandalone"),
  share: t("share.action"),
  myShares: t("share.myShares"),
  pinToRail: t("platform.pinToRail"),
  unpinFromRail: t("platform.unpinFromRail"),
  pages: t("platform.pages"),
  save: t("platform.save"),
  discard: t("platform.discard"),
  unsavedChanges: t("platform.unsavedChanges"),
}));

/** The rail's rows and every page inside (the home's cards, the app builder) open applications through this entry. */
const openApplication = useApplicationOpening(declarations);
const uninstallApplicationOpener = installPanelApplicationOpener((address, { beside }) => {
  const match = declarations.value.find((app) => app.prefix === address || (Boolean(app.home) && app.home === address));
  if (!match) return false;
  if (beside && !match.open && !match.href) return false;
  openApplication(match.id);
  return true;
});
onBeforeUnmount(uninstallApplicationOpener);
function selectRailApp(id: string) {
  if (id.startsWith("agent:")) void router.push({ path: platformRoutes.chat.path, query: { agentId: id.slice("agent:".length) } });
  else if (id !== "agent-builder") openApplication(id);
  else if (agentBuilder.value?.home) void router.push(agentBuilder.value.home);
}
provide(openApplicationKey, openApplication);
provide(platformApplicationsKey, declarations);
const shellBrand = computed<PlatformBrand>(() =>
  props.brand ? { ...props.brand, name: props.brand.name?.trim() || siteBrand.value.name } : siteBrand.value,
);
provide(platformBrandKey, shellBrand);

const recentVisit = computed(() => {
  if (catalog.error.value || host.blocked?.value) return null;
  const app = appAt(declarations.value, route.path);
  if (!app) return null;
  const catalogApp = catalog.applicationById(app.id);
  const destination = recentDestination(route, app, {
    panelApplication: Boolean(catalogApp && isPanelApplication(catalogApp)),
  });
  return destination ? JSON.stringify(destination) : null;
});
const recentVisitReporter = createRecentVisitReporter((destination) => {
  void nodeApiRequest("/api/personal-workspace/recent", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: destination,
  }).catch(() => { /* Recording a visit must not interrupt the page being opened. */ });
});
watch(recentVisit, (destination) => {
  recentVisitReporter.schedule(destination);
}, { immediate: true });
onBeforeUnmount(() => recentVisitReporter.cancel());

/** Each language retains its own name when the UI locale changes. */
const localeNames = computed(() =>
  Object.fromEntries(host.preferences.locales.map((code) => [code, localeAutonyms[code] ?? code])),
);

/** What the shown page hands to its header: the frame reads it, the header presents it. */
const pageActions = providePageActions();
/** What the shown entry's application assigns in its area, written by the application's page. */
const appTheme = provideApplicationTheme();

/**
 * The pages the platform's assembly can mount beside a conversation: the conversation application asks for one by
 * address and hands over its own navigation, so it never imports another application's page.
 */
provide(pilotPageKey, navigate => {
  const native = props.conversationPages?.(navigate);
  const panels = resolvePilotPages(navigate);
  return address => native?.(address) ?? panels(address);
});


/** The one counter a page at its own address sends its message to. */
providePlatformPageCounter(router);

/**
 * Leaving a draft with unsaved changes asks first: before the address leaves every page that edits it, and before the
 * document is closed or reloaded. The drafts stay the pages'; this frame only asks.
 */
const unsaved = provideUnsavedChanges(() =>
  confirmDanger(t("admin.leaveUnsavedConfirm"), t("admin.unsavedChanges"), {
    confirmButtonText: t("admin.leaveWithoutSaving"),
    cancelButtonText: t("common.cancel"),
  }),
);
const removeLeaveCheck = router.beforeEach((to) => unsaved.allows(to.path, to.fullPath));
function warnBeforeUnload(event: BeforeUnloadEvent) {
  if (!unsaved.dirty()) return;
  event.preventDefault();
  event.returnValue = "";
}
window.addEventListener("beforeunload", warnBeforeUnload);
onBeforeUnmount(() => {
  removeLeaveCheck();
  window.removeEventListener("beforeunload", warnBeforeUnload);
});

/**
 * Whether the account may open a page of the navigation: the applications whose column is their own (the agent
 * platform, knowledge governance) list an entry from it, by the same rule the guard and the menus read.
 */
function authorizedPath(path: string) {
  const { meta } = router.resolve(path);
  return typeof meta.entryPath === "string" ? meta.entryPath : typeof meta.page === "string" ? meta.page : path;
}
const hasPageAccess = (path: string) => host.access.canEnter(authorizedPath(path));

provide(platformPageAccessKey, hasPageAccess);
provide(pageAdmissionKey, async (address: string) => {
  const path = address.replace(/^#/, "").split("?")[0] ?? "";
  if (!path.startsWith("/") || path.startsWith("//")) {
    return { ok: false, reason: "unsupported_target", error: { code: "UNSUPPORTED_TARGET", message: "Expected a site-relative path" } };
  }
  try {
    const resolved = await resolveApplicationEntry({ path: authorizedPath(path) });
    serveOpenedEntry(router, resolved);
    if (!path.startsWith("/applications/") && !panelEntryApplication(path) && !builtinApplicationForPath(path)) {
      await catalog.ensureApplication(resolved.applicationId);
    }
    return { ok: true, openedEntry: resolved };
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 403) {
      return { ok: false, reason: "forbidden", error: { code: "FORBIDDEN", message: error.message } };
    }
    if (error instanceof ApiRequestError && error.status === 404) {
      return {
        ok: false,
        reason: path.startsWith("/applications/") ? "not_found" : "unsupported_target",
        error: { code: "NOT_FOUND", message: error.message },
      };
    }
    return {
      ok: false,
      reason: "forbidden",
      error: { code: "ACCESS_CHECK_FAILED", message: error instanceof Error ? error.message : String(error) },
    };
  }
});
provide(platformApplicationNameKey, (id: string) => declarations.value.find((app) => app.id === id)?.label ?? id);

/**
 * Why the platform shows no applications, if it shows none: the account holds no page at all.
 * The decision is the host's — it owns permissions — and this layout only renders the answer:
 * no applications, no column, the account menu alone, and the reason in the page area.
 */
const blocked = computed(() => {
  const blocked = host.blocked?.value;
  if (blocked) return { reason: blocked.reason, message: t(blocked.messageKey) };
  return null;
});
</script>

<template>
  <PlatformLayout
    :apps="railDeclarations"
    :agents="railAgents"
    :rail-defaults="railDefaults"
    :favorites="favorites ?? undefined"
    :conversation-agent="conversationAgents.current.value"
    :shortcut-read-failure="shortcutReadFailure"
    :loading="railLoading"
    :shown-page="shownPage"
    :account="account"
    :preferences="preferences"
    :locale-names="localeNames"
    :labels="labels"
    :brand="shellBrand"
    :page-actions="pageActions"
    :app-theme="appTheme"
    :app-framed="appFramed"
    :blocked="catalog.error.value ? { reason: 'no-pages', message: catalog.error.value } : blocked"
    @select-app="selectRailApp"
    @rail-visible="railVisible = $event"
    @reorder-favorites="reorderRailFavorites"
    @pin-favorite="pinRailFavorite"
    @unpin-favorite="unpinRailFavorite"
  >
    <template v-if="$slots['application-identity']" #application-identity="scope">
      <slot name="application-identity" v-bind="scope" />
    </template>
  </PlatformLayout>
</template>
