<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ChevronDown, ChevronUp, Moon, Pin, PinOff } from "lucide-vue-next";
import type {
  PlatformAccount,
  PlatformApp,
  PlatformBrand,
  PlatformPreferences,
  PlatformRailSection,
  PlatformShellLabels,
  PlatformShortcutReadFailure,
} from "./types";
import { resolveIcon, ExternalLink } from "./icons";
import PlatformAccountMenu from "./PlatformAccountMenu.vue";
import PlatformBrandMark from "./PlatformBrandMark.vue";
import { ElTooltip } from "element-plus";
import { actionTooltipProps } from "@ontomato/foundation-ui/overlay";
import { ReadFailureMark } from "@ontomato/foundation-ui/data-state";

/**
 * The platform's own rail: the ground layer of the shell, with the pin control, every application in sections and the
 * account at the foot.
 *
 * Unpinned (collapsed) by default, it shows application icons only and expands as a floating overlay on pointer hover
 * without narrowing the application surface. Pinning it keeps the rail expanded in layout flow across reloads per user.
 */
const props = defineProps<{
  apps: readonly PlatformApp[];
  shortcutReadFailure?: PlatformShortcutReadFailure;
  loading?: boolean;
  activeAppId: string | null;
  account: PlatformAccount | null;
  preferences: PlatformPreferences;
  labels: PlatformShellLabels;
  brand?: PlatformBrand;
  collapsed: boolean;
  /** The name of each supported language, for the account menu. */
  localeNames?: Readonly<Record<string, string>>;
}>();

const emit = defineEmits<{
  selectApp: [id: string];
  "update:collapsed": [value: boolean];
  /** The reader dragged the personal rows of one section into this order (their ids). */
  reorderPersonal: [ids: string[]];
  /** The reader pinned a temporary row into their favorites. */
  pin: [id: string];
  /** The reader unpinned a personal row, removing its favorite. */
  unpin: [id: string];
}>();

/** Personal rows beyond this many fold under "More" in their section. */
const PERSONAL_FOLD_LIMIT = 5;
const MORE_EXPANDED_KEY = "ontomato.platform.railMoreExpanded";

function moreStorageKey(account: PlatformAccount | null): string {
  const user = account?.userName?.trim();
  return user ? `${MORE_EXPANDED_KEY}:${encodeURIComponent(user)}` : MORE_EXPANDED_KEY;
}

/** The sections whose folded personal rows the reader left expanded, kept in this browser per account. */
function readExpandedSections(account: PlatformAccount | null): PlatformRailSection[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(moreStorageKey(account)) ?? "[]");
    return Array.isArray(stored) ? stored.filter((value): value is PlatformRailSection => typeof value === "string") : [];
  } catch {
    return [];
  }
}

const expandedSections = ref(readExpandedSections(props.account));
watch(
  () => props.account?.userName,
  () => {
    expandedSections.value = readExpandedSections(props.account);
  },
);

function toggleExpanded(section: PlatformRailSection) {
  expandedSections.value = expandedSections.value.includes(section)
    ? expandedSections.value.filter((key) => key !== section)
    : [...expandedSections.value, section];
  try {
    localStorage.setItem(moreStorageKey(props.account), JSON.stringify(expandedSections.value));
  } catch {
    // Remembering the fold state is a convenience only.
  }
}

const brandName = computed(() => props.brand?.name || props.labels.brand);
const markBrand = computed(() => ({ ...props.brand, name: brandName.value }));
const builtLabel = computed(() => props.labels.builtApplication || "App Builder");
const moreLabel = computed(() => props.labels.more || "More");
const collapseLabel = computed(() => props.labels.collapse || "Collapse");
const appLabel = (app: PlatformApp) => app.built ? `${app.label} · ${builtLabel.value}` : app.label;
const newTabLabel = (app: PlatformApp) => [appLabel(app), props.labels.opensInNewTab].filter(Boolean).join(" · ");
const standaloneActionText = computed(() => props.labels.openStandalone || props.labels.opensInNewTab || "Open standalone");
const standaloneAriaLabel = (app: PlatformApp) => `${app.label} · ${standaloneActionText.value}`;
const pinToRailText = computed(() => props.labels.pinToRail || "Pin to sidebar");
const unpinFromRailText = computed(() => props.labels.unpinFromRail || "Unpin (also removes from favorites)");
type RailPinAction = "pin" | "unpin";
const railPinAction = (app: PlatformApp): RailPinAction | null =>
  app.temporary ? "pin" : app.personal ? "unpin" : null;
const railPinText = (action: RailPinAction) => action === "pin" ? pinToRailText.value : unpinFromRailText.value;
const pinAriaLabel = (app: PlatformApp) => {
  const action = railPinAction(app);
  return action ? `${app.label} · ${railPinText(action)}` : app.label;
};
const railActionCount = (app: PlatformApp) => (railPinAction(app) ? 1 : 0) + (app.standaloneHref ? 1 : 0);
function activatePin(app: PlatformApp) {
  const action = railPinAction(app);
  if (action === "pin") emit("pin", app.id);
  else if (action === "unpin") emit("unpin", app.id);
}
function openExternal(app: PlatformApp) {
  app.open?.();
}
const moreToggleAriaLabel = (section: RailSectionView) =>
  section.expanded ? collapseLabel.value : (section.hiddenCount > 0 ? `${moreLabel.value} (${section.hiddenCount})` : moreLabel.value);

interface RailSectionView {
  key: PlatformRailSection;
  apps: PlatformApp[];
  showToggle: boolean;
  expanded: boolean;
  hiddenCount: number;
}

/**
 * The rail's scrolling sections, in order. A section shows every row the platform or the domain put there and the
 * reader's own rows after them; personal rows beyond five fold under "More", while the currently open row always stays
 * visible.
 */
const scrolling = computed<RailSectionView[]>(() => {
  const sections: RailSectionView[] = [];
  for (const key of ["top", "applications", "agents", "apps"] as const) {
    const sectionApps = props.apps.filter((app) => (app.rail ?? "apps") === key);
    if (sectionApps.length === 0 && !(key === "top" && props.shortcutReadFailure)) continue;
    const fixed = sectionApps.filter((app) => !app.personal);
    const personal = sectionApps.filter((app) => app.personal);
    const expanded = expandedSections.value.includes(key);
    if (personal.length <= PERSONAL_FOLD_LIMIT || expanded) {
      sections.push({ key, apps: sectionApps, showToggle: personal.length > PERSONAL_FOLD_LIMIT, expanded, hiddenCount: 0 });
      continue;
    }
    const head = personal.slice(0, PERSONAL_FOLD_LIMIT);
    const tail = personal.slice(PERSONAL_FOLD_LIMIT);
    const activeInTail = tail.find((app) => app.id === props.activeAppId);
    const hiddenCount = tail.length - (activeInTail ? 1 : 0);
    sections.push({
      key,
      apps: [...fixed, ...head, ...(activeInTail ? [activeInTail] : [])],
      showToggle: hiddenCount > 0,
      expanded,
      hiddenCount,
    });
  }
  return sections;
});

/**
 * The platform's own applications, at the foot of the rail above the account. They are not part of the scrolling area:
 * the business applications scroll under them, and a gap of the rail's own tone separates the two (DESIGN.md
 * "Applications and shells").
 */
const foot = computed(() => props.apps.filter((app) => app.rail === "bottom"));

function selectApp(app: PlatformApp) {
  // External applications are never the current application; they open outside the platform.
  if (app.href || app.open || app.unavailableHint) return;
  emit("selectApp", app.id);
}

/* ---- drag-and-drop reorder of the reader's own rows ---- */
type DropPosition = "before" | "after";
const dragging = ref<{ id: string; section: PlatformRailSection } | null>(null);
const draggingAppId = computed(() => dragging.value?.id ?? null);
const dropTarget = ref<{ id: string; position: DropPosition } | null>(null);

/** Every personal row of a section, folded ones included: a drop reorders the whole of them. */
const personalIds = (section: PlatformRailSection) =>
  props.apps.filter((app) => (app.rail ?? "apps") === section && app.personal).map((app) => app.id);
const isDraggable = (section: PlatformRailSection, app: PlatformApp) =>
  Boolean(app.personal) && personalIds(section).length > 1;

function reorderIds(
  ids: readonly string[],
  draggedId: string,
  targetId: string,
  position: DropPosition,
): string[] | null {
  const fromIndex = ids.indexOf(draggedId);
  const toIndex = ids.indexOf(targetId);
  if (fromIndex < 0 || toIndex < 0 || draggedId === targetId) return null;
  const next = ids.filter((id) => id !== draggedId);
  const anchorIndex = next.indexOf(targetId);
  const insertIndex = position === "after" ? anchorIndex + 1 : anchorIndex;
  next.splice(insertIndex, 0, draggedId);
  if (next.every((id, index) => id === ids[index])) return null;
  return next;
}

function resolveDropPosition(event: DragEvent, ids: readonly string[], draggedId: string, targetId: string): DropPosition {
  const targetEl = event.currentTarget as HTMLElement | null;
  const rect = targetEl?.getBoundingClientRect();
  if (rect && rect.height > 0) {
    return event.clientY > rect.top + rect.height / 2 ? "after" : "before";
  }
  return ids.indexOf(draggedId) < ids.indexOf(targetId) ? "after" : "before";
}

function clearDragState() {
  dragging.value = null;
  dropTarget.value = null;
  if (!props.collapsed) return;
  void nextTick(() => {
    try {
      if (!railRoot.value?.matches(":hover")) hovered.value = false;
    } catch {
      hovered.value = false;
    }
  });
}

/** Whether a drag over this row can drop here: a personal row of the section the dragged row belongs to. */
const acceptsDrop = (section: PlatformRailSection, app: PlatformApp) =>
  dragging.value?.section === section && isDraggable(section, app);

function onDragStart(section: PlatformRailSection, app: PlatformApp, event: DragEvent) {
  if (!isDraggable(section, app)) return;
  const origin = event.target as HTMLElement | null;
  if (origin?.closest(".rail-actions")) {
    event.preventDefault();
    return;
  }
  dragging.value = { id: app.id, section };
  dropTarget.value = null;
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", app.id);
  }
}

function onDragOver(section: PlatformRailSection, app: PlatformApp, event: DragEvent) {
  if (!acceptsDrop(section, app)) return;
  const draggedId = dragging.value!.id;
  if (draggedId === app.id) {
    dropTarget.value = null;
    return;
  }
  event.preventDefault();
  if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
  const ids = personalIds(section);
  const position = resolveDropPosition(event, ids, draggedId, app.id);
  dropTarget.value = reorderIds(ids, draggedId, app.id, position) ? { id: app.id, position } : null;
}

function onDragLeave(section: PlatformRailSection, app: PlatformApp, event: DragEvent) {
  if (!acceptsDrop(section, app)) return;
  const currentTarget = event.currentTarget as HTMLElement | null;
  const relatedTarget = event.relatedTarget as Node | null;
  if (currentTarget && relatedTarget && currentTarget.contains(relatedTarget)) return;
  if (dropTarget.value?.id === app.id) dropTarget.value = null;
}

function commitDrop(section: PlatformRailSection, targetId: string, position: DropPosition) {
  const draggedId = dragging.value?.id;
  if (!draggedId) return;
  const nextOrder = reorderIds(personalIds(section), draggedId, targetId, position);
  clearDragState();
  if (nextOrder) emit("reorderPersonal", nextOrder);
}

function onDrop(section: PlatformRailSection, app: PlatformApp, event: DragEvent) {
  if (!acceptsDrop(section, app)) return;
  event.preventDefault();
  event.stopPropagation();
  const position =
    dropTarget.value?.id === app.id
      ? dropTarget.value.position
      : resolveDropPosition(event, personalIds(section), dragging.value!.id, app.id);
  commitDrop(section, app.id, position);
}

function onSectionDragOver(section: PlatformRailSection, event: DragEvent) {
  if (dragging.value?.section !== section || !dropTarget.value) return;
  event.preventDefault();
  if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
}

function onSectionDrop(section: PlatformRailSection, event: DragEvent) {
  if (dragging.value?.section !== section || !dropTarget.value) return;
  event.preventDefault();
  commitDrop(section, dropTarget.value.id, dropTarget.value.position);
}

/* ---- hover expand & account menu ---- */
const railRoot = ref<HTMLElement | null>(null);
const hovered = ref(false);
const menuOpen = ref(false);
const menuRoot = ref<HTMLElement | null>(null);
const accountTrigger = ref<HTMLButtonElement | null>(null);

const visuallyExpanded = computed(() => !props.collapsed || hovered.value || menuOpen.value || draggingAppId.value !== null);
const floating = computed(() => props.collapsed && visuallyExpanded.value);

function onRailEnter() {
  if (props.collapsed) hovered.value = true;
}

function onRailLeave() {
  hovered.value = false;
}

function toggle() {
  const nextCollapsed = !props.collapsed;
  if (nextCollapsed) hovered.value = false;
  emit("update:collapsed", nextCollapsed);
}

function onDocumentPointer(event: PointerEvent) {
  const target = event.target as Node;
  if (menuRoot.value && !menuRoot.value.contains(target)) {
    closeMenu();
    if (props.collapsed && railRoot.value && !railRoot.value.contains(target)) {
      hovered.value = false;
    }
  }
}
function openMenu() {
  menuOpen.value = true;
  document.addEventListener("pointerdown", onDocumentPointer);
}
function closeMenu() {
  menuOpen.value = false;
  document.removeEventListener("pointerdown", onDocumentPointer);
}
function onMenuClose() {
  const restoreFocus = Boolean(menuRoot.value?.contains(document.activeElement));
  closeMenu();
  if (restoreFocus) {
    void nextTick(() => {
      accountTrigger.value?.focus();
    });
  }
  if (!props.collapsed) return;
  void nextTick(() => {
    try {
      if (!railRoot.value?.matches(":hover")) hovered.value = false;
    } catch {
      hovered.value = false;
    }
  });
}
const initial = computed(() => props.account?.userName.trim().charAt(0).toUpperCase() ?? "");
const failureTooltipPlacement = computed(() => {
  void props.preferences.locale;
  const el = railRoot.value;
  const explicitDir = el?.closest("[dir]")?.getAttribute("dir")?.toLowerCase();
  if (explicitDir === "rtl") return "left";
  if (explicitDir === "ltr") return "right";
  if (el && getComputedStyle(el).direction === "rtl") return "left";
  return typeof document !== "undefined" && document.documentElement.dir.toLowerCase() === "rtl" ? "left" : "right";
});

// Unpinning while the account menu is open closes the menu together with the rail.
watch(
  () => props.collapsed,
  (collapsed) => {
    if (collapsed) closeMenu();
  },
);

onBeforeUnmount(() => document.removeEventListener("pointerdown", onDocumentPointer));
</script>

<template>
  <nav
    ref="railRoot"
    class="platform-rail"
    :class="{ collapsed: !visuallyExpanded, unpinned: collapsed, floating }"
    :aria-label="labels.applications"
    @mouseenter="onRailEnter"
    @mouseleave="onRailLeave"
  >
    <!-- The brand mark stays stationary in the icon column; widening reveals the brand name and pin control beside it. -->
    <div class="rail-brand">
      <span class="rail-brand-mark" aria-hidden="true">
        <PlatformBrandMark :brand="markBrand" />
      </span>
      <span class="brand-name" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ brandName }}</span>
      <ElTooltip v-bind="actionTooltipProps" :content="collapsed ? labels.expandRail : labels.collapseRail">
      <button
        type="button"
        class="rail-toggle"
        :class="{ pinned: !collapsed }"
        :aria-label="collapsed ? labels.expandRail : labels.collapseRail"
        :aria-expanded="!collapsed"
        :aria-pressed="!collapsed"
        @click="toggle"
      >
        <PinOff v-if="!collapsed" :size="15" aria-hidden="true" />
        <Pin v-else :size="15" aria-hidden="true" />
      </button>
      </ElTooltip>
    </div>

    <div class="rail-scroll">
      <div v-if="loading" class="rail-skeleton" aria-busy="true" :aria-label="labels.applications">
        <span v-for="item in 6" :key="item" />
      </div>
      <template v-for="(section, index) in scrolling" :key="section.key">
        <div v-if="index > 0" class="rail-divider" aria-hidden="true" />
        <ul
          class="rail-section"
          :data-section="section.key"
          @dragover="onSectionDragOver(section.key, $event)"
          @drop="onSectionDrop(section.key, $event)"
        >
          <li
            v-for="app in section.apps"
            :key="app.id"
            :data-app-id="app.id"
            :draggable="isDraggable(section.key, app)"
            :class="{
              'rail-draggable': isDraggable(section.key, app),
              'is-dragging': draggingAppId === app.id,
              'drop-before': dropTarget?.id === app.id && dropTarget.position === 'before',
              'drop-after': dropTarget?.id === app.id && dropTarget.position === 'after',
            }"
            @dragstart="onDragStart(section.key, app, $event)"
            @dragover="onDragOver(section.key, app, $event)"
            @dragleave="onDragLeave(section.key, app, $event)"
            @drop="onDrop(section.key, app, $event)"
            @dragend="clearDragState"
          >
            <div
              v-if="app.href || app.open"
              class="rail-item external-item"
              :class="{
                active: app.built && app.id === activeAppId,
                'has-actions': visuallyExpanded && railActionCount(app) > 0,
                'action-count-1': visuallyExpanded && railActionCount(app) === 1,
              }"
            >
              <a
                v-if="app.href"
                class="rail-row external"
                :class="{ active: app.built && app.id === activeAppId }"
                :aria-current="app.built && app.id === activeAppId ? 'page' : undefined"
                :href="app.href"
                target="_blank"
                rel="noopener noreferrer"
                :data-tooltip="app.built ? newTabLabel(app) : app.label"
                data-tooltip-overflow=".rail-label"
                :aria-label="app.built ? newTabLabel(app) : !visuallyExpanded ? app.label : undefined"
              >
                <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
                <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
                <ExternalLink v-if="app.built" :size="12" class="rail-built-icon" aria-hidden="true" />
                <ExternalLink
                  v-else
                  class="rail-external"
                  :size="10"
                  :role="visuallyExpanded && labels.opensInNewTab ? 'img' : undefined"
                  :aria-label="visuallyExpanded ? labels.opensInNewTab : undefined"
                  :aria-hidden="visuallyExpanded && labels.opensInNewTab ? undefined : 'true'"
                />
              </a>
              <!-- An external application whose address the host must resolve first (a signed jump). -->
              <button
                v-else
                type="button"
                class="rail-row external"
                :data-tooltip="app.label"
                data-tooltip-overflow=".rail-label"
                :aria-label="!visuallyExpanded ? app.label : undefined"
                @click="openExternal(app)"
              >
                <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
                <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
                <ExternalLink
                  class="rail-external"
                  :size="10"
                  :role="visuallyExpanded && labels.opensInNewTab ? 'img' : undefined"
                  :aria-label="visuallyExpanded ? labels.opensInNewTab : undefined"
                  :aria-hidden="visuallyExpanded && labels.opensInNewTab ? undefined : 'true'"
                />
              </button>
              <span v-if="visuallyExpanded && railPinAction(app)" class="rail-actions">
                <ElTooltip v-if="app.temporary" v-bind="actionTooltipProps" :content="pinToRailText">
                  <button
                    type="button"
                    class="rail-action rail-pin"
                    :aria-label="pinAriaLabel(app)"
                    @click.stop="activatePin(app)"
                  >
                    <Pin :size="13" aria-hidden="true" />
                  </button>
                </ElTooltip>
                <ElTooltip v-else-if="app.personal" v-bind="actionTooltipProps" :content="unpinFromRailText">
                  <button
                    type="button"
                    class="rail-action rail-pin rail-unpin"
                    :aria-label="pinAriaLabel(app)"
                    @click.stop="activatePin(app)"
                  >
                    <Pin :size="13" fill="currentColor" aria-hidden="true" />
                  </button>
                </ElTooltip>
              </span>
            </div>
            <span
              v-else-if="app.unavailableHint"
              class="rail-row unavailable"
              aria-disabled="true"
              :data-tooltip="app.unavailableHint"
              :aria-label="!visuallyExpanded ? app.label : undefined"
            >
              <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
              <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
            </span>
            <div
              v-else
              class="rail-item"
              :class="{
                active: app.id === activeAppId,
                temporary: app.temporary,
                'has-actions': visuallyExpanded && railActionCount(app) > 0,
                'action-count-1': visuallyExpanded && railActionCount(app) === 1,
                'action-count-2': visuallyExpanded && railActionCount(app) === 2,
              }"
            >
              <button
                type="button"
                class="rail-row"
                :class="{ active: app.id === activeAppId }"
                :aria-current="app.id === activeAppId ? 'page' : undefined"
                :data-tooltip="appLabel(app)"
                data-tooltip-overflow=".rail-label"
                :aria-label="!visuallyExpanded || app.built ? appLabel(app) : undefined"
                @click="selectApp(app)"
              >
                <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
                <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
                <span v-if="app.temporary" class="rail-temporary-dot" aria-hidden="true" />
              </button>
              <span v-if="visuallyExpanded && railActionCount(app) > 0" class="rail-actions">
                <ElTooltip v-if="app.temporary" v-bind="actionTooltipProps" :content="pinToRailText">
                  <button
                    type="button"
                    class="rail-action rail-pin"
                    :aria-label="pinAriaLabel(app)"
                    @click.stop="activatePin(app)"
                  >
                    <Pin :size="13" aria-hidden="true" />
                  </button>
                </ElTooltip>
                <ElTooltip v-else-if="app.personal" v-bind="actionTooltipProps" :content="unpinFromRailText">
                  <button
                    type="button"
                    class="rail-action rail-pin rail-unpin"
                    :aria-label="pinAriaLabel(app)"
                    @click.stop="activatePin(app)"
                  >
                    <Pin :size="13" fill="currentColor" aria-hidden="true" />
                  </button>
                </ElTooltip>
                <ElTooltip v-if="app.standaloneHref" v-bind="actionTooltipProps" :content="standaloneActionText">
                  <a
                    class="rail-action rail-standalone"
                    :href="app.standaloneHref"
                    draggable="false"
                    target="_blank"
                    rel="noopener noreferrer"
                    :aria-label="standaloneAriaLabel(app)"
                  >
                    <ExternalLink :size="13" aria-hidden="true" />
                  </a>
                </ElTooltip>
              </span>
            </div>
          </li>
          <li v-if="section.key === 'top' && shortcutReadFailure">
            <ElTooltip v-bind="actionTooltipProps" :placement="failureTooltipPlacement" :content="shortcutReadFailure.reason">
              <button
                type="button"
                class="rail-row"
                :aria-label="shortcutReadFailure.label"
                @click="shortcutReadFailure.retry()"
              >
                <ReadFailureMark />
                <span class="rail-label" aria-hidden="true">{{ shortcutReadFailure.label }}</span>
              </button>
            </ElTooltip>
          </li>
          <li v-if="section.showToggle" class="rail-more-item">
            <button
              type="button"
              class="rail-row rail-more-toggle"
              :aria-expanded="section.expanded"
              :data-tooltip="moreToggleAriaLabel(section)"
              data-tooltip-overflow=".rail-label"
              :aria-label="!visuallyExpanded ? moreToggleAriaLabel(section) : undefined"
              @click="toggleExpanded(section.key)"
            >
              <ChevronUp v-if="section.expanded" class="rail-icon" :size="16" aria-hidden="true" />
              <ChevronDown v-else class="rail-icon" :size="16" aria-hidden="true" />
              <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ section.expanded ? collapseLabel : moreLabel }}</span>
              <span
                v-if="!section.expanded && section.hiddenCount > 0"
                class="rail-more-count"
                :aria-hidden="!visuallyExpanded ? 'true' : undefined"
              >
                {{ section.hiddenCount }}
              </span>
            </button>
          </li>
        </ul>
      </template>
    </div>

    <div v-if="foot.length > 0 && scrolling.length > 0" class="rail-divider rail-management-divider" aria-hidden="true" />
    <!-- Settings form the final group, above the account and outside the scrolling area. -->
    <ul v-if="foot.length > 0" class="rail-foot">
      <li v-for="app in foot" :key="app.id">
        <a
          v-if="app.href"
          class="rail-row external"
          :href="app.href"
          target="_blank"
          rel="noopener noreferrer"
          :data-tooltip="app.label"
          data-tooltip-overflow=".rail-label"
          :aria-label="!visuallyExpanded ? app.label : undefined"
        >
          <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
          <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
          <ExternalLink
            class="rail-external"
            :size="10"
            :role="visuallyExpanded && labels.opensInNewTab ? 'img' : undefined"
            :aria-label="visuallyExpanded ? labels.opensInNewTab : undefined"
            :aria-hidden="visuallyExpanded && labels.opensInNewTab ? undefined : 'true'"
          />
        </a>
        <button
          v-else-if="app.open"
          type="button"
          class="rail-row external"
          :data-tooltip="app.label"
          data-tooltip-overflow=".rail-label"
          :aria-label="!visuallyExpanded ? app.label : undefined"
          @click="app.open()"
        >
          <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
          <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
        </button>
        <span
          v-else-if="app.unavailableHint"
          class="rail-row unavailable"
          aria-disabled="true"
          :data-tooltip="app.unavailableHint"
          :aria-label="!visuallyExpanded ? app.label : undefined"
        >
          <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
          <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
        </span>
        <div
          v-else
          class="rail-item"
          :class="{
            active: app.id === activeAppId,
            temporary: app.temporary,
            'has-actions': visuallyExpanded && railActionCount(app) > 0,
            'action-count-1': visuallyExpanded && railActionCount(app) === 1,
            'action-count-2': visuallyExpanded && railActionCount(app) === 2,
          }"
        >
          <button
            type="button"
            class="rail-row"
            :class="{ active: app.id === activeAppId }"
            :aria-current="app.id === activeAppId ? 'page' : undefined"
            :data-tooltip="app.label"
            data-tooltip-overflow=".rail-label"
            :aria-label="!visuallyExpanded ? app.label : undefined"
            @click="selectApp(app)"
          >
            <component :is="resolveIcon(app.icon)" class="rail-icon" :size="16" aria-hidden="true" />
            <span class="rail-label" :aria-hidden="!visuallyExpanded ? 'true' : undefined">{{ app.label }}</span>
            <span v-if="app.temporary" class="rail-temporary-dot" aria-hidden="true" />
          </button>
          <span v-if="visuallyExpanded && railActionCount(app) > 0" class="rail-actions">
            <ElTooltip v-if="app.temporary" v-bind="actionTooltipProps" :content="pinToRailText">
              <button
                type="button"
                class="rail-action rail-pin"
                :aria-label="pinAriaLabel(app)"
                @click.stop="activatePin(app)"
              >
                <Pin :size="13" aria-hidden="true" />
              </button>
            </ElTooltip>
            <ElTooltip v-else-if="app.personal" v-bind="actionTooltipProps" :content="unpinFromRailText">
              <button
                type="button"
                class="rail-action rail-pin rail-unpin"
                :aria-label="pinAriaLabel(app)"
                @click.stop="activatePin(app)"
              >
                <Pin :size="13" fill="currentColor" aria-hidden="true" />
              </button>
            </ElTooltip>
            <ElTooltip v-if="app.standaloneHref" v-bind="actionTooltipProps" :content="standaloneActionText">
              <a
                class="rail-action rail-standalone"
                :href="app.standaloneHref"
                target="_blank"
                rel="noopener noreferrer"
                :aria-label="standaloneAriaLabel(app)"
              >
                <ExternalLink :size="13" aria-hidden="true" />
              </a>
            </ElTooltip>
          </span>
        </div>
      </li>
    </ul>

    <!--
      The account menu is the only place the theme and language are chosen, so it exists in every edition: without a
      signed-in account it holds those two and no name.
    -->
    <div ref="menuRoot" class="rail-account">
      <div class="rail-divider" aria-hidden="true" />
      <button
        ref="accountTrigger"
        type="button"
        class="account-trigger"
        aria-haspopup="menu"
        :aria-expanded="menuOpen"
        :aria-label="labels.account"
        :data-tooltip="account?.userName || labels.account"
        data-tooltip-overflow=".account-name"
        @click="menuOpen ? onMenuClose() : openMenu()"
        @keydown.escape="onMenuClose"
      >
        <span class="account-trigger-lead" aria-hidden="true">
          <span v-if="account" class="account-avatar">{{ initial }}</span>
          <Moon v-else class="account-avatar-icon" :size="16" />
        </span>
        <span class="account-name" :aria-hidden="!visuallyExpanded ? 'true' : undefined">
          {{ account ? account.userName : labels.account }}
        </span>
      </button>
      <div v-if="menuOpen" class="account-menu-anchor">
        <PlatformAccountMenu
          :account="account"
          :preferences="preferences"
          :labels="labels"
          :locale-names="localeNames"
          @close="onMenuClose"
        />
      </div>
    </div>
  </nav>
</template>

<style scoped>
.rail-skeleton {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px;
}
.rail-skeleton span {
  height: 28px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--el-text-color-secondary) 15%, transparent);
  animation: rail-pulse 1.4s ease-in-out infinite;
}
@keyframes rail-pulse {
  50% { opacity: 0.35; }
}
@media (prefers-reduced-motion: reduce) {
  .rail-skeleton span { animation: none; }
}
/*
 * The rail is the ground the application sits on: `rail` in light mode the darkest band, in dark mode the lightest. It
 * draws no divider against the application — the application's own hairline does that — and only the sections, the
 * account and the foot are separated inside it (DESIGN.md "Layout").
 */
.platform-rail {
  /*
   * Keep every icon on one stationary vertical and horizontal axis across collapsed and expanded states so hovering or
   * pinning smoothly widens the rail to reveal labels without shifting any icon.
   */
  --rail-pad-x: calc((var(--shell-platform-rail-collapsed) - var(--shell-rail-button)) / 2);
  --rail-icon-inset: calc((var(--shell-rail-button) - 16px) / 2);
  display: flex;
  flex-direction: column;
  width: var(--shell-platform-rail);
  flex-shrink: 0;
  height: 100%;
  min-height: 0;
  padding: 8px var(--rail-pad-x) 12px;
  box-sizing: border-box;
  background: var(--shell-rail-bg);
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
  transition: width var(--transition-base), box-shadow var(--transition-fast);
  overflow: visible;
}
/* Unpinned rail stays positioned over the collapsed slot so widening and narrowing slide smoothly with no layout snap. */
.platform-rail.unpinned {
  position: absolute;
  inset-block: 0;
  inset-inline-start: 0;
  z-index: 40;
}
.platform-rail.collapsed {
  width: var(--shell-platform-rail-collapsed);
}
/* Hover-expanded while unpinned: floats over the application surface without shifting or narrowing page content. */
.platform-rail.floating {
  width: var(--shell-platform-rail);
  border-radius: 0;
  border-start-end-radius: var(--radius-lg);
  border-end-end-radius: var(--radius-lg);
  border-inline-end: 1px solid var(--shell-app-edge);
  box-shadow: var(--elevation-overlay);
}
.rail-brand {
  display: flex;
  align-items: center;
  gap: 6px;
  height: var(--shell-rail-button);
  margin-bottom: 8px;
  padding: 0;
  flex-shrink: 0;
  overflow: hidden;
}
.rail-brand-mark {
  display: grid;
  place-items: center;
  width: var(--shell-rail-button);
  height: var(--shell-rail-button);
  flex-shrink: 0;
}
.brand-name {
  flex: 1;
  min-width: 0;
  font-size: var(--text-base);
  font-weight: var(--font-semibold);
  color: var(--el-text-color-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: opacity var(--transition-fast);
}
.rail-toggle {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  margin-inline-start: auto;
  margin-inline-end: 4px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
  transition: background-color var(--transition-fast), opacity var(--transition-fast);
}
.rail-toggle:hover {
  background: var(--shell-rail-hover);
  color: var(--el-text-color-primary);
}
.rail-toggle.pinned {
  color: var(--brand-link);
}
.rail-toggle.pinned:hover {
  background: var(--shell-rail-hover);
  color: var(--brand-link);
}
.rail-scroll {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-width: none;
  -ms-overflow-style: none;
}
.rail-scroll::-webkit-scrollbar {
  display: none;
}
.rail-section,
.rail-foot {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.rail-section > li,
.rail-foot > li {
  position: relative;
  min-width: 0;
}
.rail-draggable.is-dragging {
  opacity: 0.45;
}
.rail-draggable.drop-before::before,
.rail-draggable.drop-after::after {
  content: "";
  position: absolute;
  inset-inline: 6px;
  height: 2px;
  border-radius: var(--radius-full);
  background: var(--brand-link);
  pointer-events: none;
  z-index: 2;
}
.rail-draggable.drop-before::before {
  top: -2px;
}
.rail-draggable.drop-after::after {
  bottom: -2px;
}
/* Management stays above the account and has the same separator as the other application groups. */
.rail-foot {
  flex-shrink: 0;
  overflow: hidden;
}
/* The hairline between the rail's sections: stretches smoothly with the rail while keeping identical vertical rhythm. */
.rail-divider {
  flex: 0 0 1px;
  height: 1px;
  margin: 8px 6px;
  background: var(--el-border-color);
}
.rail-item {
  position: relative;
  display: flex;
  align-items: center;
  width: 100%;
  height: var(--shell-rail-button);
  border-radius: var(--radius-md);
  overflow: hidden;
  transition: background-color var(--transition-fast);
}
.rail-item.has-actions:hover {
  background: var(--shell-rail-hover);
}
.rail-item.has-actions.active {
  background: var(--shell-rail-selected);
}
.rail-item.has-actions.active:hover {
  background: var(--shell-rail-selected-hover);
}
.rail-item.has-actions > .rail-row {
  flex: 1;
  min-width: 0;
  background: transparent;
}
.rail-item.action-count-1 > .rail-row {
  padding-inline-end: 32px;
}
.rail-item.action-count-2 > .rail-row {
  padding-inline-end: 60px;
}
.rail-item.has-actions > .rail-row:hover,
.rail-item.has-actions > .rail-row.active,
.rail-item.has-actions > .rail-row.active:hover {
  background: transparent;
}
.rail-actions {
  position: absolute;
  top: 50%;
  inset-inline-end: 4px;
  transform: translateY(-50%);
  display: flex;
  align-items: center;
  gap: 4px;
  z-index: 1;
}
.rail-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  flex: 0 0 24px;
  padding: 0;
  box-sizing: border-box;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--el-text-color-tertiary);
  font: inherit;
  text-decoration: none;
  cursor: pointer;
  opacity: 0;
  pointer-events: none;
  transition: background-color var(--transition-fast), color var(--transition-fast), opacity var(--transition-fast);
}
.rail-item:hover .rail-action,
.rail-item:focus-within .rail-action {
  opacity: 1;
  pointer-events: auto;
  color: var(--el-text-color-secondary);
}
.rail-action:hover,
.rail-action:focus-visible {
  background: var(--shell-rail-hover);
  color: var(--el-text-color-primary);
  opacity: 1;
}
.rail-action:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
.rail-item.temporary > .rail-row,
.rail-item.temporary > .rail-row.active {
  color: var(--el-text-color-secondary);
}
.rail-temporary-dot {
  position: absolute;
  inset-block-start: 7px;
  inset-inline-start: calc(var(--rail-icon-inset) + 11px);
  width: 5px;
  height: 5px;
  border-radius: var(--radius-full);
  background: var(--el-text-color-tertiary);
  box-shadow: 0 0 0 1px var(--shell-rail-bg);
  opacity: 0;
  pointer-events: none;
}
.rail-row.active .rail-temporary-dot {
  background: var(--brand-link);
}
.platform-rail.collapsed .rail-temporary-dot {
  opacity: 1;
}
.rail-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: var(--rail-icon-inset);
  width: 100%;
  height: var(--shell-rail-button);
  padding-block: 0;
  padding-inline: var(--rail-icon-inset) 10px;
  box-sizing: border-box;
  border: 0;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--el-text-color-regular);
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
  font-weight: var(--font-normal);
  text-align: start;
  text-decoration: none;
  white-space: nowrap;
  overflow: hidden;
  cursor: pointer;
  transition: background-color var(--transition-fast);
}
.rail-icon {
  flex-shrink: 0;
  color: var(--el-text-color-secondary);
}
.rail-row:hover:not(.unavailable) {
  background: var(--shell-rail-hover);
  color: var(--el-text-color-primary);
}
.rail-row.active {
  background: var(--shell-rail-selected);
  color: var(--el-text-color-primary);
  font-weight: var(--font-semibold);
}
.rail-row.active .rail-icon {
  color: var(--brand-link);
}
.rail-row.active:hover {
  background: var(--shell-rail-selected-hover);
}
.rail-row:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
.rail-row.unavailable {
  cursor: default;
  color: var(--el-text-color-tertiary);
}
.rail-row.unavailable .rail-icon,
.rail-row .rail-external {
  color: var(--el-text-color-tertiary);
}
/*
 * Every row stays single-line at a fixed height so icons below never shift when the rail widens; long names clip with
 * an ellipsis and reveal their full title on hover.
 */
.rail-label {
  flex: 1;
  min-width: 0;
  line-height: 1.25;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: opacity var(--transition-fast);
}
.rail-external {
  flex-shrink: 0;
  transition: opacity var(--transition-fast);
}
.rail-built-icon {
  flex: none;
  color: var(--el-text-color-secondary);
  opacity: 0.8;
  transition: opacity var(--transition-fast);
}
.rail-more-toggle {
  color: var(--el-text-color-secondary);
}
.rail-more-count {
  flex-shrink: 0;
  font-size: var(--text-xs);
  line-height: var(--leading-xs);
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-tertiary);
  transition: opacity var(--transition-fast);
}
.rail-account {
  position: relative;
  flex-shrink: 0;
}
.account-trigger {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  height: var(--shell-rail-button);
  padding-block: 0;
  padding-inline: 0 10px;
  box-sizing: border-box;
  border: 0;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--el-text-color-regular);
  font: inherit;
  text-align: start;
  white-space: nowrap;
  overflow: hidden;
  cursor: pointer;
  transition: background-color var(--transition-fast);
}
.account-trigger-lead {
  display: grid;
  place-items: center;
  width: var(--shell-rail-button);
  height: var(--shell-rail-button);
  flex-shrink: 0;
}
.account-trigger:hover {
  background: var(--shell-rail-hover);
  color: var(--el-text-color-primary);
}
.account-avatar-icon {
  flex-shrink: 0;
  color: var(--el-text-color-secondary);
}
.account-avatar {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border-radius: var(--radius-full);
  background: var(--el-color-primary-light-9);
  color: var(--brand-link);
  font-size: var(--text-xs);
  font-weight: var(--font-semibold);
}
.account-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: opacity var(--transition-fast);
}
.platform-rail.collapsed .brand-name,
.platform-rail.collapsed .rail-toggle,
.platform-rail.collapsed .rail-label,
.platform-rail.collapsed .rail-external,
.platform-rail.collapsed .rail-built-icon,
.platform-rail.collapsed .rail-more-count,
.platform-rail.collapsed .account-name {
  opacity: 0;
  pointer-events: none;
}
/* The menu anchors to the account row and opens upward, or beside the rail when it is collapsed. */
.account-menu-anchor {
  position: absolute;
  z-index: 30;
  inset-block-end: calc(100% + 4px);
  inset-inline-start: 0;
}
.platform-rail.collapsed .account-menu-anchor {
  inset-inline-start: calc(100% + 4px);
  inset-block-end: 0;
}
.rail-toggle:focus-visible,
.rail-row:focus-visible,
.account-trigger:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
</style>
