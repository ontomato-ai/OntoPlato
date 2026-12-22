<script setup lang="ts">
import { computed, provide, ref, shallowRef, watch } from "vue";
import { Share2 } from "lucide-vue-next";
import { clearExternalLinkTab, externalLinkOf, externalLinkTab, rememberExternalLinkTab } from "./external-link";
import { allowsStandalone, isPanelApplication } from "@ontomato/contracts/platform-identity";
import { panelUsePath, type PanelCurrentUser } from "@ontomato/contracts/panel-host";
import { isApplicationPanelUse, type ApplicationOpenResponse } from "@ontomato/contracts/product-panels";
import { useRoute, useRouter, RouterView, RouterLink } from "vue-router";
import type { PanelThemeOverrides } from "@ontomato/contracts/panel-manifest";
import { workbenchAuth } from "@ontomato/platform-core/utils/auth";
import { PlatformPageHeader, PlatformShell, useAppTheme, type AppMenuGroup, type PlatformAccount, type PlatformBrand, type PlatformPageActions, type PlatformPreferences, type PlatformShellLabels, type PlatformShortcutReadFailure } from "@ontomato/platform-shell";
import { panelOverlayContainerKey, platformCurrentUserKey } from "@ontomato/panel-runtime";
import ApplicationFrameHost, { type ApplicationFrameSpec } from "./ApplicationFrameHost.vue";
import type { HomeItemRef } from "@ontomato/contracts/platform-home";
import { agentAvatar, avatarIcon } from "@ontomato/agent-shell-ui";
import type { PlatformAppDeclaration } from "./apps";
import { railApp } from "./apps";
import {
  canUseAsTemporaryRailItem,
  nextRailEntryOrigin,
  railCurrentAgent,
  railEntries,
  railTemporaryOwner,
  readRailEntryOrigin,
  readTemporaryRailItems,
  rememberRailEntryOrigin,
  rememberTemporaryRailItem,
  type RailAgent,
  type RailEntryOrigin,
} from "./application-shortcuts";
import type { ConversationAgent } from "./conversation-agent";
import { useApplicationCatalog } from "./catalog";
import { routeEntryPath, routeOpenedEntry } from "./panel-entries";
import CreateShareLinkDialog from "./share/CreateShareLinkDialog.vue";

/**
 * The page the current address shows: its words, and whether it draws its own header. Which application it belongs to is
 * not given here: the address decides that, so the shell cannot name one application while showing another's page.
 */
export interface PlatformShownPage {
  title: string;
  description?: string | null;
  /** The page draws its own header (the ontology manager's pages, the conversation). */
  ownHeader?: boolean;
}

const props = defineProps<{
  /** The applications the account may see, in rail order. */
  apps: readonly PlatformAppDeclaration[];
  /** The agent platform's agents the reader may talk to; the rail shows those the defaults or favorites name. */
  agents?: readonly RailAgent[];
  /** What the domain shows everyone, ahead of the reader's own favorites. */
  railDefaults?: readonly HomeItemRef[];
  favorites?: readonly HomeItemRef[];
  /** The agent a conversation on the page is talking to, as that conversation reports it. */
  conversationAgent?: ConversationAgent | null;
  shortcutReadFailure?: PlatformShortcutReadFailure;
  loading?: boolean;
  /** Where the address belongs and what it shows; null on an address that is no page (a conversation). */
  shownPage: PlatformShownPage | null;
  account: PlatformAccount | null;
  preferences: PlatformPreferences;
  /** The name of each supported language, in the words the shell shows. */
  localeNames?: Readonly<Record<string, string>>;
  labels: PlatformShellLabels;
  brand?: PlatformBrand;
  /** What the shown page handed to its header: its own buttons and its draft's Save. */
  pageActions: PlatformPageActions | null;
  /** The shown entry's application theme, assigned on the application's area: its menu and its page, never the rail. */
  appTheme?: PanelThemeOverrides | null;
  /** The shown application draws its own frame in its area: no menu column, header or gutter of the platform's. */
  appFramed?: boolean;
  /** The host shows no application at all (the account holds no page). */
  blocked?: { reason: "no-pages"; message: string } | null;
}>();

const currentUser = computed<PanelCurrentUser | null>(() => {
  const fromAccount = props.account?.userName?.trim();
  if (fromAccount) return { displayName: fromAccount };
  try {
    const fromAuth = workbenchAuth.getUserInfo()?.userName?.trim();
    return fromAuth ? { displayName: fromAuth } : null;
  } catch {
    return null;
  }
});
provide(platformCurrentUserKey, currentUser);

/** The application's area: its menu column and its page, beside the platform's rail and account area. */
const appBody = ref<HTMLElement | null>(null);
useAppTheme(appBody, () => props.appTheme, () => props.preferences.theme);
provide(panelOverlayContainerKey, appBody);

const emit = defineEmits<{
  selectApp: [id: string];
  railVisible: [visible: boolean];
  reorderFavorites: [kind: HomeItemRef["kind"], ids: string[]];
  pinFavorite: [item: HomeItemRef];
  unpinFavorite: [item: HomeItemRef];
}>();

/** The application whose prefix holds an address, the longest match winning: the rail's current row follows the address. */
function appFor(path: string): PlatformAppDeclaration | null {
  let match: PlatformAppDeclaration | null = null;
  for (const app of props.apps ?? []) {
    // The application gallery owns `/applications` alone; `/applications/<id>` belongs to that application.
    if (path !== app.prefix && (app.id === "application-gallery" || !path.startsWith(`${app.prefix}/`))) continue;
    if (!match || app.prefix.length > match.prefix.length) match = app;
  }
  return match;
}

const route = useRoute();
const router = useRouter();
const catalog = useApplicationCatalog();
/** An agent's rail row is keyed apart from the applications'. */
const AGENT_ROW = "agent:";
const activeAppId = computed(() => appFor(route.path)?.id ?? null);
const activeApp = computed(() => props.apps.find((app) => app.id === activeAppId.value) ?? null);
/** The agent the current conversation reports, only while the address still belongs to its application. */
const reportedAgentId = computed(() => {
  const agent = props.conversationAgent;
  return agent && agent.applicationId === activeAppId.value ? agent.agentId : null;
});

function credentialForTemporaryOwner() {
  try {
    return workbenchAuth.getToken() ?? workbenchAuth.getApiKey();
  } catch {
    return null;
  }
}
const temporaryOwner = railTemporaryOwner(credentialForTemporaryOwner());
/** How the reader came into the current application; the rail marks what they clicked (see `RailEntryOrigin`). */
const entryOrigin = ref<RailEntryOrigin | null>(readRailEntryOrigin(temporaryOwner));
function setEntryOrigin(origin: RailEntryOrigin | null) {
  if (origin?.applicationId === entryOrigin.value?.applicationId && origin?.via === entryOrigin.value?.via) return;
  entryOrigin.value = origin ? rememberRailEntryOrigin(temporaryOwner, origin) : null;
}
watch(
  () => [activeAppId.value, route.query.agentId] as const,
  ([applicationId, agentId]) => {
    setEntryOrigin(nextRailEntryOrigin(entryOrigin.value, applicationId, typeof agentId === "string" && agentId ? agentId : null));
  },
  { immediate: true },
);
/** The agent the rail treats as current: only one the reader came in through, or switched to after coming in that way. */
const currentAgentId = computed(() => railCurrentAgent(entryOrigin.value, activeAppId.value, reportedAgentId.value));
const temporaryItems = ref(readTemporaryRailItems(temporaryOwner));
const railFacts = () => ({
  apps: props.apps ?? [],
  agents: props.agents ?? [],
  defaults: props.railDefaults ?? [],
  favorites: props.favorites ?? [],
});
function rememberOpenedTemporary(kind: HomeItemRef["kind"], id: string | null) {
  if (!id || !props.favorites || temporaryItems.value[kind] === id) return;
  if (!canUseAsTemporaryRailItem(railFacts(), { kind, id } as HomeItemRef)) return;
  temporaryItems.value = rememberTemporaryRailItem(temporaryOwner, kind, id);
}
watch(
  () => [activeAppId.value, currentAgentId.value, props.apps, props.agents, props.railDefaults, props.favorites] as const,
  () => {
    rememberOpenedTemporary("application", activeAppId.value);
    rememberOpenedTemporary("agent", currentAgentId.value);
  },
  { immediate: true },
);

const entries = computed(() => railEntries({
  ...railFacts(),
  ...(props.favorites
    ? {
        temporary: temporaryItems.value,
        current: { applicationId: activeAppId.value, agentId: currentAgentId.value },
      }
    : {}),
}));
const railApps = computed(() =>
  entries.value.map(entry => {
    if (entry.kind === "application") {
      // An application the reader opens from the rail opens in the platform; its external link is copied from its header.
      return {
        ...railApp(entry.app, entry.section, entry.personal, () => emit("selectApp", entry.app.id)),
        ...(entry.temporary ? { temporary: true } : {}),
      };
    }
    return {
      id: AGENT_ROW + entry.agent.id,
      label: entry.agent.name,
      icon: avatarIcon(agentAvatar(entry.agent.icon).key),
      rail: entry.section,
      personal: entry.personal,
      ...(entry.agent.standaloneAddress ? { standaloneHref: externalLinkOf(entry.agent.standaloneAddress) } : {}),
      ...(entry.temporary ? { temporary: true } : {}),
    };
  }),
);
function reorderRows(ids: string[]) {
  const agents = ids.filter(id => id.startsWith(AGENT_ROW));
  if (agents.length) emit("reorderFavorites", "agent", agents.map(id => id.slice(AGENT_ROW.length)));
  else emit("reorderFavorites", "application", ids);
}
function favoriteOfRow(id: string): HomeItemRef {
  return id.startsWith(AGENT_ROW)
    ? { kind: "agent", id: id.slice(AGENT_ROW.length) }
    : { kind: "application", id };
}
/** A click on an application's own row says the reader came in through the application, even from one of its agents. */
function selectRailRow(id: string) {
  if (!id.startsWith(AGENT_ROW)) setEntryOrigin({ applicationId: id, via: "application" });
  emit("selectApp", id);
}
function pinRow(id: string) {
  emit("pinFavorite", favoriteOfRow(id));
}
function unpinRow(id: string) {
  emit("unpinFavorite", favoriteOfRow(id));
}
/**
 * The row the rail marks: the agent the reader came in through (or switched to after coming in that way), when the rail
 * shows it; otherwise the current application, which stays marked while its own agent picker switches agents.
 */
const activeRowId = computed(() => {
  const row = currentAgentId.value ? AGENT_ROW + currentAgentId.value : null;
  return row && railApps.value.some(app => app.id === row) ? row : activeAppId.value;
});
/**
 * An external link's tab (big main's ruling, 2026-11-21): an address the reader opened with `standalone=1` shows the
 * application without the platform's rail (and so without its account area); everything else - the menu or the
 * application's frame, the page header with its commands, the content, the composer - is drawn as in the platform. The
 * tab stays so as the reader goes to another entry, another application or a conversation; each entry is admitted as
 * ever.
 */
const activeOpenedEntry = shallowRef<{ path: string; entry: ApplicationOpenResponse } | null>(null);
const currentOpenedEntry = computed<ApplicationOpenResponse | null>(() => {
  const entryPath = routeEntryPath(route);
  if (activeOpenedEntry.value?.path === entryPath) return activeOpenedEntry.value.entry;
  return routeOpenedEntry(route, entryPath);
});
function reportOpenedEntry(path: string, entry: ApplicationOpenResponse) {
  activeOpenedEntry.value = { path, entry };
}
const externalTab = ref(externalLinkTab());
const standaloneRequested = ref(route.query.standalone === "1");
const standaloneSource = computed(() => currentOpenedEntry.value ?? activeApp.value);
const standaloneAllowed = computed(() => allowsStandalone(standaloneSource.value));
const hideRail = computed(() => {
  if (!standaloneAllowed.value) return false;
  if (externalTab.value) return true;
  return route.query.standalone === "1" || standaloneRequested.value;
});
watch(hideRail, (hidden) => emit("railVisible", !hidden), { immediate: true });
watch(
  [() => route.query.standalone, standaloneSource],
  ([flag, source]) => {
    if (flag === "1") standaloneRequested.value = true;
    if (source && !allowsStandalone(source)) {
      standaloneRequested.value = false;
      if (externalTab.value) {
        externalTab.value = false;
        clearExternalLinkTab();
      }
      if (flag !== undefined) {
        const { standalone: _dropped, ...rest } = route.query;
        void router.replace({ path: route.path, query: rest, hash: route.hash });
      }
      return;
    }
    if (!standaloneRequested.value || externalTab.value) return;
    if (source === null) return;
    standaloneRequested.value = false;
    externalTab.value = true;
    rememberExternalLinkTab();
  },
  { immediate: true },
);
/**
 * Any route belonging to an application with a declared frame panel (hybrid built-in applications such as Ontology
 * manager, native built-in applications such as System settings, or pure panel applications) runs inside the single
 * persistent outer frame host so switching between native pages and panel entries never tears down the frame.
 */
const activePageId = computed(() => (route.meta.page as string | undefined) ?? route.path);
const applicationFrame = computed<ApplicationFrameSpec | null>(() => {
  if (props.blocked) return null;
  const app = activeApp.value;
  if (!app?.framePanelId) return null;
  const groups: AppMenuGroup[] = (app.groups ?? []).map((group) => ({
    key: group.key,
    ...(group.label ? { label: group.label } : {}),
    items: group.pages,
  }));
  return {
    applicationId: app.id,
    framePanelId: app.framePanelId,
    title: app.label,
    groups: groups.length > 0 ? groups : null,
    activePageId: activePageId.value,
    ...(app.singleEntry !== undefined ? { singleEntry: app.singleEntry } : {}),
  };
});

/**
 * The one header above the page: in a framed menu application it names the page (the application's name heads the
 * column); an application of one page is named by its own header (the object browser). A page that draws its own header
 * (the ontology manager's, the external MCP services) is left to draw it, so no page has two.
 */
const hasFrameMenu = computed(() => Boolean(applicationFrame.value && !applicationFrame.value.singleEntry));
const headerTitle = computed(() =>
  (hasFrameMenu.value ? props.shownPage?.title : activeApp.value?.label) ?? props.shownPage?.title ?? "");
const headerDescription = computed(() =>
  (hasFrameMenu.value ? props.shownPage?.description : activeApp.value?.description)
    ?? props.shownPage?.description ?? null,
);
const headerShown = computed(() => !props.blocked && props.shownPage !== null && !props.shownPage.ownHeader && !props.appFramed);
const headerLabels = computed(() => ({
  save: props.labels.save,
  discard: props.labels.discard,
  unsavedChanges: props.labels.unsavedChanges,
}));

const shareDialogOpen = ref(false);
const shareTarget = computed<{ applicationId: string; startAddress: string } | null>(() => {
  if (props.blocked) return null;
  const opened = currentOpenedEntry.value;
  if (opened && !isApplicationPanelUse(opened.use)) return null;
  const app = activeApp.value;
  let applicationId: string;
  if (app) {
    if (!app.built || !allowsStandalone(opened ?? app)) return null;
    applicationId = app.id;
  } else if (opened) {
    if (!opened.allowStandalone) return null;
    const catalogApp = catalog.applicationById(opened.applicationId);
    const domainPanelApp = catalogApp
      ? catalogApp.kind === "product" && isPanelApplication(catalogApp)
      : route.path.startsWith("/applications/");
    if (!domainPanelApp) return null;
    applicationId = opened.applicationId;
  } else {
    return null;
  }
  const basePath = opened && isApplicationPanelUse(opened.use)
    ? panelUsePath(opened.use.path)
    : panelUsePath(route.path);
  const [, rawSearch = ""] = route.fullPath.split("?");
  const query = new URLSearchParams(rawSearch.split("#")[0] ?? "");
  query.delete("standalone");
  const search = query.toString();
  return {
    applicationId,
    startAddress: search ? `${basePath}?${search}` : basePath,
  };
});
watch(shareTarget, (target) => {
  if (!target) shareDialogOpen.value = false;
});
const shareLabel = computed(() => props.labels.share || "Share");
</script>

<template>
  <PlatformShell
    :loading="loading"
    :hide-rail="hideRail"
    :apps="blocked ? [] : railApps"
    :shortcut-read-failure="blocked ? undefined : shortcutReadFailure"
    :active-app-id="activeRowId"
    :account="account"
    :preferences="preferences"
    :locale-names="localeNames"
    :labels="labels"
    :brand="brand"
    @select-app="selectRailRow"
    @reorder-personal="reorderRows"
    @pin="pinRow"
    @unpin="unpinRow"
  >
    <!--
      One page area for every application, so the page is mounted once even when the catalog arrives after initial
      render: ApplicationFrameHost keeps the page in place and moves it into `<current-entry>` once the frame attaches.
    -->
    <div ref="appBody" class="platform-app-body" :class="{ 'has-frame-bar': Boolean(shareTarget) }">
      <div v-if="shareTarget" class="platform-app-frame-bar">
        <button
          type="button"
          class="platform-share-trigger"
          data-share-trigger
          :aria-label="shareLabel"
          @click="shareDialogOpen = true"
        >
          <Share2 :size="14" aria-hidden="true" />
          <span>{{ shareLabel }}</span>
        </button>
      </div>
      <slot v-if="activeApp && !blocked" name="application-identity" :application="activeApp" />
      <ApplicationFrameHost
        :frame="applicationFrame"
        :opened-entry="currentOpenedEntry"
        :blocked="Boolean(blocked)"
        @opened-entry="reportOpenedEntry"
      >
        <div class="platform-app-page">
          <PlatformPageHeader
            v-if="headerShown"
            :title="headerTitle"
            :description="headerDescription"
            :actions="pageActions?.actions"
            :draft="pageActions?.draft ?? null"
            :labels="headerLabels"
            :more-label="labels.more"
            @save="pageActions?.draft?.save()"
            @discard="pageActions?.draft?.discard()"
          />
          <div v-if="blocked" class="platform-blocked" role="alert">{{ blocked.message }}</div>
          <!--
            A page that draws its own header carries its own gutter; every other page gets it here, once, with the header's.
          -->
          <div
            v-else
            class="platform-page-body platform-page-gutter"
            :class="{ 'own-header': shownPage?.ownHeader === true, 'own-frame': shownPage === null || appFramed }"
          >
            <RouterView />
          </div>
        </div>
      </ApplicationFrameHost>
      <CreateShareLinkDialog
        v-if="shareDialogOpen && shareTarget"
        :application-id="shareTarget.applicationId"
        :start-address="shareTarget.startAddress"
        :current-user-name="currentUser?.displayName ?? null"
        @closed="shareDialogOpen = false"
      />
    </div>
  </PlatformShell>
</template>

<style scoped>
/*
 * The page area is the application's: it fills the surface beside the rail. Its side padding is the header's gutter
 * (`platform-page-gutter`), so a title, a toolbar and the content under them start at the same place and no page writes
 * a side padding of its own.
 */
.platform-page-body {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
  overflow: auto;
  padding-block: var(--page-content-gap) var(--spacing-xl);
  container: platform-page / inline-size;
}
/*
 * A page with a header of its own carries that header's gutter, and so does an application whose pages are not in the
 * navigation (the dashboards, the scheduled tasks): its own frame takes the gutter, so it is not given twice.
 */
.platform-page-body.own-header,
.platform-page-body.own-frame {
  padding: 0;
}
.platform-page-body:has(> .panel-application-area),
.platform-page-body:has(> .panel-host) {
  padding: 0;
  overflow: hidden;
}
.platform-page-body :deep(.platform-page) {
  height: 100%;
}
.platform-app-body {
  display: flex;
  flex: 1;
  min-height: 0;
}
.platform-app-body.has-frame-bar {
  flex-direction: column;
}
.platform-app-frame-bar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: flex-end;
  padding-block: var(--spacing-xs);
  padding-inline: var(--spacing-md);
  border-block-end: 1px solid var(--el-border-color-lighter);
  background: var(--shell-workspace-bg, var(--el-bg-color));
}
.platform-share-trigger {
  display: inline-flex;
  align-items: center;
  gap: var(--spacing-xs);
  height: 28px;
  padding-inline: var(--spacing-sm);
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-sm);
  background: var(--el-fill-color-blank);
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
  line-height: 1;
  cursor: pointer;
}
.platform-share-trigger:hover,
.platform-share-trigger:focus-visible {
  border-color: var(--el-border-color-dark);
  background: var(--el-fill-color-light);
  color: var(--el-text-color-primary);
}
.platform-app-page {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  min-height: 0;
}
.platform-blocked {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: center;
  color: var(--el-text-color-secondary);
  font-size: var(--text-base);
}
@media(max-width:600px){
  .platform-app-page{flex:1;overflow:hidden}
}
</style>
