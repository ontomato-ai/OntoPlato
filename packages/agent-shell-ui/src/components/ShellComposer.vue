<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ArrowUp, CircleAlert, GripHorizontal, LoaderCircle, MessageSquare, Minus, Paperclip, Send, Square, X, Zap } from "lucide-vue-next";
import { ActionTooltip } from "@ontomato/foundation-ui/overlay";
import type { AgentSkillShortcut } from "@ontomato/contracts/agent-host";
import { USER_ATTACHMENT_IMAGE_TYPES, isUserAttachmentImage } from "@ontomato/contracts/user-attachments";
import type { ShellLabels } from "../types";
import { pastedImageFile, type AttachmentTray, type PendingAttachment } from "../composer-attachments";
import { formatSize } from "../artifacts";
import { artifactIcon } from "../icons";
import type { ComposerEntry } from "../page-composer-entry";
import { resolveShortcutPrompt } from "../shortcuts";
import { useComposerCollapsed } from "../composer-collapsed";
import AttachmentThumbnail from "./AttachmentThumbnail.vue";
import {
  clampComposerFloatPosition,
  composerFloatArea,
  currentComposerFloatPosition,
  draggedComposerFloatPosition,
  readComposerFabPosition,
  readComposerPosition,
  writeComposerFabPosition,
  writeComposerPosition,
  type ComposerFloatPosition,
} from "../composer-float-position";

/**
 * The one message box of the platform: the conversation shell's, the platform home's question box and the composer at
 * the foot of a page. One control; where it stands decides its shape (the user's decision, 2026-11-18, against Codex).
 *
 * In a conversation it is one block three lines high: two lines to write in and a line of controls under them — what the
 * message carries on the left, send or stop on the right. Two lines are not a limit: the block grows upward with the
 * message to eight lines and scrolls inside after that.
 *
 * Floating over a page (`floating`) it takes as little of the page as it can. Its upper layer holds its drag grip at
 * the left, the agent the message goes to (`agent`) in the middle and its fold button at the right; its lower layer is
 * one line of input and send, growing upward to six lines and scrolling after that. The grip drags the box inside the
 * page area, and this browser remembers that place separately from the round button's. Folded, the whole box becomes a
 * round button at the page's lower right; opened again, what was being written is still there. The fold is the reader's
 * own choice and this browser remembers it.
 *
 * A host may put more controls beside the agent (`tools`, the home's own choices). A narrow width gives way in the input,
 * never in the send button.
 *
 * While the agent works (`busy`) the reader still sends: the message goes into the running reply. The stop button stands
 * beside the send button then, which shows once there is something to send. Only a message still on its way (`sending`)
 * holds the next one back, and the box keeps its text until it can go.
 *
 * Given a `tray`, the box takes files and images for the message: from its attach button, pasted, or dropped on it. Images
 * show as square thumbnails matching sent messages and other files as cards above the input until the message goes; what the
 * agent cannot use, or what is over the limits, is refused as it is picked, with the reason. Whoever sends the message
 * uploads them and clears the tray.
 */
const props = defineProps<{
  busy: boolean;
  sending?: boolean;
  disabled?: boolean;
  autofocus?: boolean;
  minLines?: number;
  sendIcon?: "arrow" | "plane";
  sendText?: string;
  /** The box floats over a page (a page's foot, a full page beside the conversation) rather than standing under a conversation. */
  floating?: boolean;
  /** A floating box also names its fold and its round button; a conversation's box has neither. */
  labels: Pick<ShellLabels, "placeholder" | "send" | "stop"> & Partial<Pick<ShellLabels, "collapseComposer" | "expandComposer" | "attachments" | "shortcuts">>;
  /** The files the message carries; without it the box takes text only. */
  tray?: AttachmentTray;
  /** Shortcuts declared by the current agent's skills; absent or empty hides the menu. */
  shortcuts?: readonly AgentSkillShortcut[];
  /** Latest report path in the conversation, substituted into shortcut prompts when referenced. */
  latestReportPath?: string | null;
  /**
   * A panel's conversation entry asking this box to show (design U18): it opens, takes the entry's text when there is
   * one, and waits for the reader to send. Each new `seq` is one request.
   */
  entry?: ComposerEntry | null;
}>();
const emit = defineEmits<{ send: [text: string]; stop: [] }>();
const draft = defineModel<string>("draft");
const text = ref(draft.value ?? "");
const input = ref<HTMLTextAreaElement | null>(null);
const composing = ref(false);
let pendingDraft: string | undefined;

function setText(value: string) {
  if (text.value === value) return;
  text.value = value;
  if (draft.value !== undefined && draft.value !== value) draft.value = value;
}

const inputText = computed({
  get: () => text.value,
  set: value => { if (pendingDraft === undefined) setText(value); },
});

watch(draft, value => {
  if (value === undefined || value === text.value) {
    pendingDraft = undefined;
  } else if (composing.value) {
    pendingDraft = value;
  } else {
    text.value = value;
  }
});

function finishComposition(event: CompositionEvent) {
  composing.value = false;
  if (pendingDraft === undefined) return;
  // A distinct external prefill or reset wins once the browser finishes composing.
  text.value = pendingDraft;
  (event.target as HTMLTextAreaElement).value = pendingDraft;
  pendingDraft = undefined;
}

const hasText = computed(() => text.value.trim().length > 0);
const canSend = computed(() => !props.sending && !props.disabled && hasText.value);
const tooltipText = (value: unknown) => typeof value === "function" ? String((value as () => unknown)()) : String(value ?? "");
const { collapsed, setCollapsed } = useComposerCollapsed();
/** Only a floating box folds; the conversation's own is always there. */
/** Opened by an entry this time: the reader's remembered fold stays as it was. */
const opened = ref(false);
const folded = computed(() => props.floating && collapsed.value && !opened.value);

/**
 * Where the round button stands inside its page area. It is measured inward from the area's lower right, so the same
 * remembered place fits pages of different widths; when the area shrinks past it, the button is pulled back into view.
 * The stylesheet's corner remains the default until the reader drags it.
 */
const fab = ref<HTMLButtonElement | null>(null);
const fabPosition = ref<ComposerFloatPosition | null>(null);
const fabDragging = ref(false);
let rememberedFabPosition = readComposerFabPosition();
let fabArea: HTMLElement | null = null;
let fabDrag: {
  pointerId: number;
  x: number;
  y: number;
  start: ComposerFloatPosition;
  moved: boolean;
  target: HTMLElement;
} | null = null;
let suppressFabClickUntil = 0;

const fabStyle = computed(() => fabPosition.value
  ? { right: `${fabPosition.value.right}px`, bottom: `${fabPosition.value.bottom}px` }
  : undefined);
const fabSize = () => ({ width: fab.value?.offsetWidth ?? 44, height: fab.value?.offsetHeight ?? 44 });
const fabAreaSize = () => ({
  width: fabArea?.clientWidth ?? window.innerWidth,
  height: fabArea?.clientHeight ?? window.innerHeight,
});
const clampFabPosition = (position: ComposerFloatPosition) => clampComposerFloatPosition(position, fabAreaSize(), fabSize());

/** Draws the remembered or default place clamped to the area as it is now; a remembered place is kept clamped too. */
function syncFabPosition() {
  const element = fab.value;
  if (!element || !folded.value) return;
  fabArea ??= composerFloatArea(element);
  // Another visible page may have been dragged since this instance was drawn; storage is their shared place.
  rememberedFabPosition = readComposerFabPosition() ?? rememberedFabPosition;
  const current = rememberedFabPosition ?? fabPosition.value ?? currentComposerFloatPosition(element, fabArea);
  const next = clampFabPosition(current);
  fabPosition.value = next;
  if (rememberedFabPosition) {
    rememberedFabPosition = next;
    writeComposerFabPosition(next);
  }
}

const fabAreaSizer = new ResizeObserver(() => syncFabPosition());
watch(fab, (element) => {
  fabAreaSizer.disconnect();
  fabArea = element ? composerFloatArea(element) : null;
  if (fabArea) fabAreaSizer.observe(fabArea);
  if (element) syncFabPosition();
}, { flush: "post" });

function moveFabDrag(event: PointerEvent) {
  if (!fabDrag || event.pointerId !== fabDrag.pointerId) return;
  const dx = event.clientX - fabDrag.x;
  const dy = event.clientY - fabDrag.y;
  fabPosition.value = draggedComposerFloatPosition(fabDrag.start, dx, dy, fabAreaSize(), fabSize());
  if (Math.hypot(dx, dy) >= 4) {
    fabDrag.moved = true;
    fabDragging.value = true;
  }
}

function finishFabDrag(event?: PointerEvent) {
  if (!fabDrag || (event && event.pointerId !== fabDrag.pointerId)) return;
  const { target, moved } = fabDrag;
  target.removeEventListener("pointermove", moveFabDrag);
  target.removeEventListener("pointerup", finishFabDrag);
  target.removeEventListener("pointercancel", finishFabDrag);
  target.removeEventListener("lostpointercapture", finishFabDrag);
  fabDrag = null;
  fabDragging.value = false;
  if (!moved || !fabPosition.value) return;
  rememberedFabPosition = clampFabPosition(fabPosition.value);
  fabPosition.value = rememberedFabPosition;
  writeComposerFabPosition(rememberedFabPosition);
  suppressFabClickUntil = performance.now() + 300;
}

function startFabDrag(event: PointerEvent) {
  if (event.pointerType === "mouse" && event.button !== 0) return;
  const target = event.currentTarget as HTMLElement;
  fabArea = composerFloatArea(target);
  syncFabPosition();
  const start = fabPosition.value ?? currentComposerFloatPosition(target, fabArea);
  fabDrag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, start, moved: false, target };
  target.setPointerCapture(event.pointerId);
  target.addEventListener("pointermove", moveFabDrag);
  target.addEventListener("pointerup", finishFabDrag);
  target.addEventListener("pointercancel", finishFabDrag);
  target.addEventListener("lostpointercapture", finishFabDrag);
}

function activateFab() {
  if (performance.now() < suppressFabClickUntil) return;
  unfold();
}

/**
 * The expanded floating box has its own remembered place, separate from the round button's. Its placement element is
 * the positioning reference: as wide as the page's content and as high as the box, on the dock's bottom line, with the
 * box at its bottom center until the reader drags it. It only lays out the dock (what is stacked above it); the page
 * keeps no room for it.
 */
const placement = ref<HTMLElement | null>(null);
const box = ref<HTMLFormElement | null>(null);
const composerPosition = ref<ComposerFloatPosition | null>(null);
const composerHeight = ref(0);
const composerDragging = ref(false);
let rememberedComposerPosition = composerPosition.value;
let composerDrag: {
  pointerId: number;
  x: number;
  y: number;
  start: ComposerFloatPosition;
  moved: boolean;
  target: HTMLElement;
} | null = null;

const placementStyle = computed(() => (props.floating ? { height: `${composerHeight.value}px` } : undefined));
// The stored distances count inward from the placement's lower right, the box's resting bottom line.
const composerStyle = computed(() => {
  if (!props.floating || !composerPosition.value) return undefined;
  return { right: `${composerPosition.value.right}px`, bottom: `${composerPosition.value.bottom}px` };
});

/**
 * The box's horizontal room is its placement element (the page's content width). Its vertical room reaches from the
 * page area's top to that element's bottom, so a remembered place is pulled back when the window shrinks.
 */
function composerBoundary(): HTMLElement {
  let node = placement.value?.parentElement ?? null;
  while (node) {
    if (getComputedStyle(node).position === "relative") return node;
    node = node.parentElement;
  }
  return document.documentElement;
}

const composerAreaSize = () => {
  const root = placement.value;
  if (!root) return { width: window.innerWidth, height: window.innerHeight };
  const vertical = root.getBoundingClientRect().bottom - composerBoundary().getBoundingClientRect().top;
  return { width: root.clientWidth, height: Math.max(0, vertical) };
};
const composerSize = () => ({
  width: box.value?.offsetWidth ?? 0,
  height: box.value?.offsetHeight ?? composerHeight.value,
});
const clampComposerPosition = (position: ComposerFloatPosition) => {
  const area = composerAreaSize();
  const part = composerSize();
  // Before the page has a layout (or while it is hidden) there is no real bound to clamp to; wait for the resize.
  if (area.width <= 0 || area.height <= 0 || part.width <= 0 || part.height <= 0) return position;
  return clampComposerFloatPosition(position, area, part);
};

/** Measures and draws the remembered place clamped to the page area as it is now. */
function syncComposerPosition() {
  const element = box.value;
  if (!element || !placement.value || !props.floating || folded.value) return;
  composerHeight.value = Math.ceil(element.offsetHeight);
  // Another visible page may have been dragged since this instance was drawn; storage is their shared place.
  rememberedComposerPosition = readComposerPosition() ?? rememberedComposerPosition;
  const current = rememberedComposerPosition ?? composerPosition.value;
  if (!current) return;
  const next = clampComposerPosition(current);
  composerPosition.value = next;
  if (rememberedComposerPosition) {
    rememberedComposerPosition = next;
    writeComposerPosition(next);
  }
}

const composerPlacementSizer = new ResizeObserver(() => syncComposerPosition());
watch(placement, (element) => {
  composerPlacementSizer.disconnect();
  if (!element) return;
  composerPlacementSizer.observe(element);
  composerPlacementSizer.observe(composerBoundary());
  syncComposerPosition();
}, { flush: "post" });
const composerBoxSizer = new ResizeObserver(() => syncComposerPosition());
watch(box, (element, previous) => {
  if (previous) composerBoxSizer.unobserve(previous);
  if (element) composerBoxSizer.observe(element);
  if (element) syncComposerPosition();
}, { flush: "post" });

function moveComposerDrag(event: PointerEvent) {
  if (!composerDrag || event.pointerId !== composerDrag.pointerId) return;
  const dx = event.clientX - composerDrag.x;
  const dy = event.clientY - composerDrag.y;
  composerPosition.value = draggedComposerFloatPosition(composerDrag.start, dx, dy, composerAreaSize(), composerSize());
  if (dx !== 0 || dy !== 0) {
    composerDrag.moved = true;
    composerDragging.value = true;
  }
}

function finishComposerDrag(event?: PointerEvent) {
  if (!composerDrag || (event && event.pointerId !== composerDrag.pointerId)) return;
  const { target, moved } = composerDrag;
  target.removeEventListener("pointermove", moveComposerDrag);
  target.removeEventListener("pointerup", finishComposerDrag);
  target.removeEventListener("pointercancel", finishComposerDrag);
  target.removeEventListener("lostpointercapture", finishComposerDrag);
  composerDrag = null;
  composerDragging.value = false;
  if (!moved || !composerPosition.value) return;
  rememberedComposerPosition = clampComposerPosition(composerPosition.value);
  composerPosition.value = rememberedComposerPosition;
  writeComposerPosition(rememberedComposerPosition);
}

function startComposerDrag(event: PointerEvent) {
  if (event.pointerType === "mouse" && event.button !== 0) return;
  const element = box.value;
  const root = placement.value;
  if (!element || !root) return;
  event.preventDefault();
  const target = event.currentTarget as HTMLElement;
  syncComposerPosition();
  const start = composerPosition.value ?? currentComposerFloatPosition(element, root);
  composerDrag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, start, moved: false, target };
  target.setPointerCapture(event.pointerId);
  target.addEventListener("pointermove", moveComposerDrag);
  target.addEventListener("pointerup", finishComposerDrag);
  target.addEventListener("pointercancel", finishComposerDrag);
  target.addEventListener("lostpointercapture", finishComposerDrag);
}

function syncFloatingPositions() {
  syncFabPosition();
  syncComposerPosition();
}

/** The lines the input shows before it grows, and the lines it grows to before it scrolls. */
const lines = computed(() => (props.floating ? { least: 1, most: 6 } : { least: Math.min(8, Math.max(1, props.minLines ?? 2)), most: 8 }));

/**
 * The input is as tall as the message, between its least and most lines; past the most, it scrolls inside. It is
 * measured again whenever the text or its width changes; the placeholder is a single line, cut with an ellipsis.
 */
function resize() {
  const el = input.value;
  if (!el) return;
  el.style.height = "auto";
  const style = getComputedStyle(el);
  const line = Number.parseFloat(style.lineHeight);
  const padding = Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom);
  const written = Math.max(1, Math.round((el.scrollHeight - padding) / line));
  const shown = Math.min(Math.max(written, lines.value.least), lines.value.most);
  el.style.height = `${shown * line + padding}px`;
  el.style.overflowY = written > lines.value.most ? "auto" : "hidden";
}
// After the textarea shows the change; a composer closed meanwhile (sent from the full page) is not measured.
watch([text, lines, folded], resize, { flush: "post" });
const sizer = new ResizeObserver(() => resize());
watch(input, (el, previous) => {
  if (previous) sizer.unobserve(previous);
  if (el) sizer.observe(el);
});
onMounted(resize);
onMounted(() => window.addEventListener("resize", syncFloatingPositions));
onBeforeUnmount(() => {
  sizer.disconnect();
  fabAreaSizer.disconnect();
  finishFabDrag();
  composerPlacementSizer.disconnect();
  composerBoxSizer.disconnect();
  finishComposerDrag();
  closeShortcutMenu();
  window.removeEventListener("resize", syncFloatingPositions);
});

function submit() {
  if (!canSend.value || composing.value) return;
  emit("send", text.value);
  if (draft.value === undefined) text.value = "";
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === "Enter" && !event.shiftKey && !composing.value && !event.isComposing) {
    event.preventDefault();
    submit();
  }
}

/** Folding keeps what was written: it is the same box, out of the page's way. */
function fold() {
  opened.value = false;
  setCollapsed(true);
}

watch(() => props.entry?.seq, () => {
  const entry = props.entry;
  if (!entry) return;
  opened.value = true;
  if (entry.text !== null) setText(entry.text);
  void Promise.resolve().then(() => input.value?.focus());
}, { immediate: true });
function unfold() {
  setCollapsed(false);
  void Promise.resolve().then(() => input.value?.focus());
}

/** Attaching: offered with a tray, off (with its reason) when the agent can use neither files nor images. */
const attach = computed(() => (props.tray && props.labels.attachments ? { tray: props.tray, labels: props.labels.attachments } : null));
const attachSupport = computed(() => attach.value?.tray.support.value ?? null);
const attachOff = computed(() => !attachSupport.value || (!attachSupport.value.files && !attachSupport.value.images));
const attachTitle = computed(() => {
  const labels = attach.value?.labels;
  if (!labels) return "";
  return attachOff.value ? labels.unavailable : attachSupport.value!.files ? labels.add : labels.addImages;
});
const attachAccept = computed(() => (attachSupport.value && !attachSupport.value.files ? USER_ATTACHMENT_IMAGE_TYPES.join(",") : undefined));
/** The reason the attach button is off, shown when the reader tries it anyway. */
const attachNotice = ref(false);
const picker = ref<HTMLInputElement | null>(null);
const dropping = ref(false);
const notices = computed(() => {
  const current = attach.value;
  if (!current) return [];
  const refused = current.tray.refusals.map((refusal) => current.labels.refused[refusal.reason](refusal.name));
  return attachNotice.value && attachOff.value ? [current.labels.unavailable, ...refused] : refused;
});
const isImageThumbnail = (item: PendingAttachment) => item.image && Boolean(item.preview);
const showImageAsFileHint = computed(() =>
  Boolean(attach.value && attachSupport.value && !attachSupport.value.images && attach.value.tray.items.some((item) => item.image)),
);

function openPicker() {
  if (props.disabled) return;
  attachNotice.value = attachOff.value;
  if (!attachOff.value) picker.value?.click();
}

function addFiles(files: FileList | readonly File[] | null | undefined) {
  if (!attach.value || !files?.length || props.disabled) return;
  attachNotice.value = attachOff.value;
  void attach.value.tray.add([...files]);
}

function picked(event: Event) {
  const element = event.target as HTMLInputElement;
  addFiles(element.files);
  element.value = "";
}

/** A pasted screenshot or file joins the message; pasted text stays the textarea's. */
function pasted(event: ClipboardEvent) {
  const files = event.clipboardData?.files;
  if (!attach.value || !files?.length) return;
  event.preventDefault();
  const labels = attach.value.labels;
  addFiles([...files].map((file) => isUserAttachmentImage(file.type) ? pastedImageFile(file, labels.pastedImageName) : file));
}

const carriesFiles = (event: DragEvent) => Boolean(attach.value && event.dataTransfer?.types.includes("Files"));
function dragOver(event: DragEvent) {
  if (!carriesFiles(event)) return;
  event.preventDefault();
  dropping.value = true;
}
function dropped(event: DragEvent) {
  dropping.value = false;
  if (!carriesFiles(event)) return;
  event.preventDefault();
  addFiles(event.dataTransfer?.files);
}

/** Skill shortcut menu: opens in the top layer so the composer's overflow clipping never cuts it off. */
const visibleShortcuts = computed(() => props.shortcuts ?? []);
const shortcutMenuOpen = ref(false);
const shortcutRoot = ref<HTMLElement | null>(null);
const shortcutTrigger = ref<HTMLButtonElement | null>(null);
const shortcutPopup = ref<HTMLElement | null>(null);
const shortcutPopupStyle = ref<Record<string, string>>({});

function onShortcutDocumentPointer(event: PointerEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (shortcutRoot.value?.contains(target) || shortcutPopup.value?.contains(target)) return;
  closeShortcutMenu();
}

function positionShortcutMenu() {
  const trigger = shortcutTrigger.value?.getBoundingClientRect();
  if (!trigger) return;
  const width = Math.min(260, window.innerWidth - 32);
  const gap = 6;
  const above = trigger.top - gap - 16;
  const below = window.innerHeight - trigger.bottom - gap - 16;
  const opensUp = above >= 100 || above >= below;
  shortcutPopupStyle.value = {
    left: `${Math.max(16, Math.min(trigger.left, window.innerWidth - width - 16))}px`,
    ...(opensUp
      ? { bottom: `${window.innerHeight - trigger.top + gap}px`, maxHeight: `${Math.max(80, above)}px` }
      : { top: `${trigger.bottom + gap}px`, maxHeight: `${Math.max(80, below)}px` }),
    minWidth: `${Math.min(180, width)}px`,
    maxWidth: `${width}px`,
  };
}

async function openShortcutMenu() {
  if (props.disabled || !visibleShortcuts.value.length) return;
  shortcutMenuOpen.value = true;
  positionShortcutMenu();
  await nextTick();
  if (!shortcutMenuOpen.value) return;
  if (shortcutPopup.value && !shortcutPopup.value.matches(":popover-open")) {
    shortcutPopup.value.showPopover?.();
  }
  document.addEventListener("pointerdown", onShortcutDocumentPointer);
  window.addEventListener("resize", positionShortcutMenu);
  document.addEventListener("scroll", positionShortcutMenu, true);
}

function closeShortcutMenu(restoreFocus = false) {
  if (!shortcutMenuOpen.value) return;
  if (restoreFocus) shortcutTrigger.value?.focus();
  shortcutPopup.value?.hidePopover?.();
  shortcutMenuOpen.value = false;
  document.removeEventListener("pointerdown", onShortcutDocumentPointer);
  window.removeEventListener("resize", positionShortcutMenu);
  document.removeEventListener("scroll", positionShortcutMenu, true);
}

function applyShortcut(shortcut: AgentSkillShortcut) {
  const resolved = resolveShortcutPrompt(shortcut, props.latestReportPath);
  closeShortcutMenu(false);
  setText(resolved);
  void nextTick(() => {
    const el = input.value;
    if (!el) return;
    el.focus();
    el.setSelectionRange(resolved.length, resolved.length);
  });
}

watch(visibleShortcuts, (list) => {
  if (!list.length) closeShortcutMenu();
});

defineExpose({ focus: () => input.value?.focus() });
</script>

<template>
  <button
    v-if="folded"
    ref="fab"
    type="button"
    class="composer-unfold"
    :class="{ dragging: fabDragging }"
    :style="fabStyle"
    :title="labels.expandComposer"
    :aria-label="labels.expandComposer"
    @pointerdown="startFabDrag"
    @click="activateFab"
  >
    <MessageSquare :size="20" :stroke-width="2.1" aria-hidden="true" />
  </button>
  <div
    v-else
    ref="placement"
    class="composer-placement"
    :class="{ floating }"
    :style="placementStyle"
  >
  <form
    ref="box"
    class="composer"
    :class="{ disabled, floating, placed: floating && composerPosition !== null, dragging: composerDragging, dropping }"
    :style="composerStyle"
    @submit.prevent="submit"
    @dragover="dragOver"
    @dragleave="dropping = false"
    @drop="dropped"
  >
    <!-- A floating box's upper layer: its drag grip at the left, the agent and host choices in the middle, its fold at the right. -->
    <div v-if="floating" class="composer-bar">
      <span class="composer-drag" @pointerdown="startComposerDrag">
        <GripHorizontal :size="16" aria-hidden="true" />
      </span>
      <div v-if="$slots.agent" class="composer-agent"><slot name="agent" /></div>
      <div v-if="$slots.tools" class="composer-tools"><slot name="tools" /></div>
      <button type="button" class="composer-fold" :title="labels.collapseComposer" :aria-label="labels.collapseComposer" @click="fold">
        <Minus :size="16" />
      </button>
    </div>
    <div v-if="attach && (attach.tray.items.length || notices.length)" class="composer-attachments">
      <ul v-if="attach.tray.items.length" class="attachment-cards">
        <li
          v-for="item in attach.tray.items"
          :key="item.id"
          class="attachment-card"
          :class="[item.status, { image: isImageThumbnail(item) }]"
        >
          <template v-if="isImageThumbnail(item)">
            <AttachmentThumbnail :src="item.preview" :alt="item.name" :title="item.name">
              <span v-if="item.status === 'uploading' || item.status === 'failed'" class="attachment-thumb-status" :class="item.status">
                <template v-if="item.status === 'uploading'">
                  <LoaderCircle :size="16" class="sending-spinner" aria-hidden="true" />
                  <span class="sr-only">{{ attach.labels.uploading }}</span>
                </template>
                <template v-else>
                  <CircleAlert :size="14" aria-hidden="true" />
                  <span>{{ attach.labels.failed }}</span>
                </template>
              </span>
            </AttachmentThumbnail>
          </template>
          <template v-else>
            <span class="attachment-icon"><component :is="artifactIcon(item.name)" :size="18" aria-hidden="true" /></span>
            <span class="attachment-text">
              <span class="attachment-name" :title="item.name">{{ item.name }}</span>
              <span class="attachment-meta">
                <template v-if="item.status === 'uploading'">
                  <LoaderCircle :size="12" class="sending-spinner" aria-hidden="true" />{{ attach.labels.uploading }}
                </template>
                <template v-else-if="item.status === 'failed'">
                  <CircleAlert :size="12" aria-hidden="true" />{{ attach.labels.failed }}
                </template>
                <template v-else>{{ formatSize(item.file.size) }}</template>
              </span>
            </span>
          </template>
          <button
            type="button"
            class="attachment-remove"
            :title="attach.labels.remove"
            :aria-label="`${attach.labels.remove} ${item.name}`"
            :disabled="sending || item.status === 'uploading'"
            @click="attach.tray.remove(item.id)"
          >
            <X :size="12" aria-hidden="true" />
          </button>
        </li>
      </ul>
      <p v-if="showImageAsFileHint" class="attachment-hint">
        <CircleAlert :size="13" aria-hidden="true" />{{ attach.labels.imageAsFile }}
      </p>
      <p v-for="notice in notices" :key="notice" class="attachment-notice" role="alert">
        <CircleAlert :size="13" aria-hidden="true" />{{ notice }}
      </p>
    </div>
    <div class="composer-body">
      <textarea
        ref="input"
        v-model="inputText"
        rows="1"
        :placeholder="labels.placeholder"
        :aria-label="labels.placeholder"
        :disabled="disabled"
        :autofocus="autofocus"
        @keydown="onKeydown"
        @compositionstart="composing = true"
        @compositionend="finishComposition"
        @paste="pasted"
      />
      <div class="composer-controls">
        <template v-if="attach">
          <input ref="picker" type="file" multiple hidden :accept="attachAccept" @change="picked">
          <button
            type="button"
            class="composer-attach"
            :class="{ off: attachOff }"
            :title="attachTitle"
            :aria-label="attachTitle"
            :aria-disabled="attachOff || disabled || undefined"
            @click="openPicker"
          >
            <Paperclip :size="16" aria-hidden="true" />
          </button>
        </template>
        <div v-if="visibleShortcuts.length" ref="shortcutRoot" class="composer-shortcuts">
          <button
            ref="shortcutTrigger"
            type="button"
            class="composer-shortcuts-trigger"
            aria-haspopup="menu"
            :aria-expanded="shortcutMenuOpen"
            :aria-label="labels.shortcuts ?? 'Shortcuts'"
            :title="labels.shortcuts ?? 'Shortcuts'"
            :disabled="disabled"
            @click="shortcutMenuOpen ? closeShortcutMenu() : openShortcutMenu()"
            @keydown.escape.stop="closeShortcutMenu(true)"
          >
            <Zap :size="14" aria-hidden="true" />
            <span class="composer-shortcuts-label">{{ labels.shortcuts ?? "Shortcuts" }}</span>
          </button>
          <ul
            v-if="shortcutMenuOpen"
            ref="shortcutPopup"
            popover="manual"
            :style="shortcutPopupStyle"
            class="composer-shortcuts-menu"
            role="menu"
            :aria-label="labels.shortcuts ?? 'Shortcuts'"
            @keydown.escape.stop="closeShortcutMenu(true)"
          >
            <li v-for="shortcut in visibleShortcuts" :key="shortcut.id" role="none">
              <button
                type="button"
                class="composer-shortcut-item"
                role="menuitem"
                @click="applyShortcut(shortcut)"
              >
                {{ shortcut.label }}
              </button>
            </li>
          </ul>
        </div>
        <template v-if="!floating">
          <div v-if="$slots.agent" class="composer-agent"><slot name="agent" /></div>
          <div v-if="$slots.tools" class="composer-tools"><slot name="tools" /></div>
        </template>
        <div v-if="$slots.context" class="composer-context"><slot name="context" /></div>
        <div class="composer-actions">
           <ActionTooltip v-if="busy && !sending" :content="tooltipText(labels.stop)">
          <button
            type="button"
            class="composer-button stop"
            :aria-label="labels.stop"
            @click="emit('stop')"
          >
            <Square :size="12" fill="currentColor" />
          </button>
          </ActionTooltip>
           <ActionTooltip v-if="sending || !busy || hasText" :content="tooltipText(labels.send)">
          <button
            type="submit"
            class="composer-button"
            :class="{ 'composer-button-text': sendText }"
            :disabled="!canSend"
             :aria-label="labels.send"
             :aria-busy="sending || undefined"
          >
             <LoaderCircle v-if="sending" :size="16" class="sending-spinner" aria-hidden="true" />
              <span v-else-if="sendText">{{ sendText }}</span>
              <Send v-else-if="sendIcon === 'plane'" :size="13" aria-hidden="true" />
            <ArrowUp v-else :size="16" aria-hidden="true" />
          </button>
          </ActionTooltip>
        </div>
      </div>
    </div>
  </form>
  </div>
</template>

<style scoped>
.composer-button.composer-button-text { inline-size: auto; padding-inline: var(--spacing-md); }
/* The files the message carries: a row of cards above the input, wrapping when there are many. */
.composer-attachments {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
  padding: var(--spacing-sm) var(--spacing-sm) 0 var(--spacing-md);
}
.attachment-cards {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: var(--spacing-xs);
  margin: 0;
  padding: 0;
  list-style: none;
}
.attachment-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  max-width: 220px;
  min-width: 0;
  padding: 4px 26px 4px 4px;
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-md);
  background: var(--el-fill-color-lighter);
}
.attachment-card.failed { border-color: var(--el-color-danger); }
.attachment-card.image {
  padding: 0;
  border: 0;
  background: transparent;
}
.attachment-card.image.failed {
  --attachment-thumbnail-border: var(--el-color-danger);
}
.attachment-icon {
  flex-shrink: 0;
  width: 36px;
  height: 36px;
  border-radius: var(--radius-sm);
  display: grid;
  place-items: center;
  background: var(--el-fill-color);
  color: var(--el-text-color-secondary);
}
.attachment-thumb-status {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  padding: 20px 6px 6px;
  background: rgba(15, 23, 42, 0.56);
  color: #fff;
  font-size: var(--text-xs);
  line-height: 1.25;
  text-align: center;
}
.attachment-thumb-status.failed {
  background: color-mix(in srgb, var(--el-color-danger) 76%, rgba(15, 23, 42, 0.45));
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
.attachment-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.attachment-name,
.attachment-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.attachment-name {
  color: var(--el-text-color-primary);
  font-size: var(--text-sm);
}
.attachment-meta {
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  white-space: normal;
}
.attachment-card.failed .attachment-meta { color: var(--el-color-danger); }
.attachment-remove {
  position: absolute;
  top: 4px;
  right: 4px;
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: var(--radius-full);
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
}
.attachment-remove:hover:not(:disabled) { background: var(--el-fill-color); }
.attachment-remove:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}
.attachment-remove:disabled { cursor: default; opacity: 0.4; }
.attachment-card.image .attachment-remove {
  top: 4px;
  right: 4px;
  z-index: 1;
  width: 20px;
  height: 20px;
  background: rgba(15, 23, 42, 0.64);
  color: #fff;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.18);
}
.attachment-card.image .attachment-remove:hover:not(:disabled) {
  background: rgba(15, 23, 42, 0.84);
}
.attachment-hint {
  display: flex;
  align-items: center;
  gap: 4px;
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
}
.attachment-notice {
  display: flex;
  align-items: center;
  gap: 4px;
  margin: 0;
  color: var(--el-color-danger);
  font-size: var(--text-xs);
}
.composer-attach {
  display: grid;
  place-items: center;
  flex-shrink: 0;
  width: var(--control-height-sm);
  height: var(--control-height-sm);
  border: 0;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
}
.composer-attach:hover:not(.off) { background: var(--el-fill-color); color: var(--el-text-color-primary); }
.composer-attach.off { color: var(--el-text-color-disabled); cursor: not-allowed; }
.composer-attach:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}
.composer-shortcuts {
  position: relative;
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
}
.composer-shortcuts-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: var(--control-height-sm);
  padding: 0 8px;
  border: 0;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--el-text-color-secondary);
  font: inherit;
  font-size: var(--text-xs);
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
}
.composer-shortcuts-trigger:hover:not(:disabled),
.composer-shortcuts-trigger[aria-expanded="true"] {
  background: var(--el-fill-color);
  color: var(--el-text-color-primary);
}
.composer-shortcuts-trigger:disabled {
  color: var(--el-text-color-disabled);
  cursor: not-allowed;
}
.composer-shortcuts-trigger:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}
.composer-shortcuts-menu {
  position: fixed;
  inset: auto;
  margin: 0;
  padding: var(--spacing-xs);
  overflow-y: auto;
  box-sizing: border-box;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--radius-md);
  background: var(--el-bg-color-overlay);
  box-shadow: var(--elevation-overlay);
}
.composer-shortcut-item {
  display: flex;
  align-items: center;
  width: 100%;
  padding: 7px 10px;
  box-sizing: border-box;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--el-text-color-primary);
  font: inherit;
  font-size: var(--text-sm);
  line-height: var(--leading-sm);
  text-align: start;
  cursor: pointer;
}
.composer-shortcut-item:hover {
  background: var(--shell-panel-hover, var(--el-fill-color-light));
}
.composer-shortcut-item:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
@container shell-composer (max-width: 320px) {
  .composer-shortcuts-label {
    display: none;
  }
}
.composer.dropping { border-color: var(--el-color-primary); border-style: dashed; }
.sending-spinner { animation: composer-spin 1s linear infinite; }
@keyframes composer-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .sending-spinner { animation: none; } }
/*
 * The placement element is invisible. Floating, it is the box's positioning reference across the page's content width
 * and as high as the box; it never takes the pointer itself: only the box does.
 */
.composer-placement {
  min-width: 0;
}
.composer-placement.floating {
  position: relative;
  flex: none;
  width: 100%;
  overflow: visible;
  pointer-events: none;
}
.composer-placement.floating .composer.floating {
  position: absolute;
  left: 50%;
  bottom: 0;
  width: min(760px, 100%);
  transform: translateX(-50%);
}
.composer-placement.floating .composer.floating.placed {
  left: auto;
  transform: none;
}
/*
 * One block. Under a conversation: the input across the whole width, two lines high to start, and the controls on the
 * line under it — what the message carries on the left, send on the right. Floating over a page: an upper layer with the
 * drag grip and the agent, and a lower layer where the input and send share one line. The conversation shell raises it
 * through --shell-composer-shadow; embedded chats keep it flat.
 */
.composer {
  container: shell-composer / inline-size;
  --composer-control: var(--control-height);
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  border: 1px solid var(--el-border-color-dark);
  border-radius: var(--radius-2xl);
  background: var(--el-bg-color);
  box-shadow: var(--shell-composer-shadow, none);
  overflow: hidden;
  pointer-events: auto;
  transition:
    border-color var(--transition-fast),
    box-shadow var(--transition-fast);
}
.composer:focus-within {
  border-color: var(--el-color-primary);
}
.composer.disabled {
  opacity: 0.6;
}
.composer-body {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
  padding: var(--spacing-sm) var(--spacing-sm) var(--spacing-sm) var(--spacing-md);
}
.composer-controls {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
/* Floating: the lower layer is one line, input and send, the input growing upward and send staying at its foot. */
.composer.floating .composer-body {
  flex-direction: row;
  align-items: flex-end;
}
.composer.floating .composer-controls {
  flex-shrink: 0;
}
.composer.floating textarea {
  flex: 1 1 auto;
}
.composer-bar {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  min-width: 0;
  padding: var(--spacing-xs) var(--spacing-sm);
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: var(--el-fill-color-light);
}
.composer-drag,
.composer-fold,
.composer-unfold {
  display: grid;
  place-items: center;
  flex-shrink: 0;
  border: 0;
  color: var(--el-text-color-secondary);
  cursor: pointer;
}
.composer-drag,
.composer-fold {
  width: var(--control-height-sm);
  height: var(--control-height-sm);
  border-radius: var(--radius-md);
  background: transparent;
}
.composer-drag {
  touch-action: none;
  user-select: none;
}
.composer-drag,
.composer-drag:hover {
  cursor: grab;
}
.composer.dragging .composer-drag,
.composer.dragging .composer-drag:hover {
  cursor: grabbing;
  background: var(--el-fill-color);
}
.composer-fold {
  margin-inline-start: auto;
}
.composer-drag:hover,
.composer-fold:hover {
  background: var(--el-fill-color);
}
/*
 * Folded: a prominent brand-filled round FAB floating at the page's lower right by default. It is absolute and the page
 * keeps no room for it; dragging only changes its inward distances inside the page area, and pointer capture keeps the
 * drag with the button above panel frames.
 */
.composer-unfold {
  position: absolute;
  right: var(--page-gutter);
  bottom: var(--shell-composer-fab-foot);
  pointer-events: auto;
  touch-action: none;
  width: 44px;
  height: 44px;
  border: 1px solid color-mix(in srgb, var(--on-primary) 22%, var(--el-color-primary));
  border-radius: var(--radius-full);
  background: var(--el-color-primary);
  color: var(--on-primary);
  box-shadow:
    0 0 0 2px color-mix(in srgb, var(--el-bg-color) 88%, transparent),
    0 6px 18px color-mix(in srgb, var(--el-color-primary) 34%, rgba(0, 0, 0, 0.2)),
    0 2px 6px rgba(0, 0, 0, 0.14);
  transition:
    background-color var(--transition-fast),
    box-shadow var(--transition-fast),
    transform var(--transition-fast);
}
.composer-unfold:hover {
  background: var(--brand-primary-hover);
  box-shadow:
    0 0 0 2px color-mix(in srgb, var(--el-bg-color) 92%, transparent),
    0 8px 22px color-mix(in srgb, var(--el-color-primary) 44%, rgba(0, 0, 0, 0.24)),
    0 3px 8px rgba(0, 0, 0, 0.18);
  transform: translateY(-1px);
}
.composer-unfold:active {
  transform: translateY(0) scale(0.97);
}
.composer-unfold,
.composer-unfold.dragging {
  cursor: grab;
}
.composer-unfold.dragging,
.composer-unfold.dragging:hover,
.composer-unfold.dragging:active {
  cursor: grabbing;
  transform: none;
}
@media (prefers-reduced-motion: reduce) {
  .composer-unfold {
    transition: none;
  }
  .composer-unfold:hover,
  .composer-unfold:active {
    transform: none;
  }
}
.composer-agent,
.composer-tools {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: var(--spacing-xs);
  min-width: 0;
}
/* Narrow, the agent choice gives way before anything else: its name is cut to an ellipsis, then to the avatar alone. */
.composer-agent {
  flex-shrink: 1;
  max-width: 60%;
}
@container shell-composer (max-width: 300px) {
  .composer-agent .agent-switch:not(.home) .switch-name {
    display: none;
  }
}
/*
 * The message takes the width; its height is the one its lines set as it grows. Under a conversation it stands in a
 * column, where a flexible basis would override that height, so it does not flex there; floating, it shares one line with
 * send and takes what that line leaves.
 */
textarea {
  flex: none;
  width: 100%;
  min-width: 0;
  padding: calc((var(--composer-control) - var(--leading-base)) / 2) 0;
  box-sizing: border-box;
  border: 0;
  outline: none;
  resize: none;
  overflow-y: hidden;
  background: transparent;
  color: var(--el-text-color-primary);
  font: inherit;
  font-size: var(--text-base);
  line-height: var(--leading-base);
}
textarea::placeholder {
  color: var(--el-text-color-placeholder);
  /* One line, cut short: a long hint never makes the box taller than a message. */
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
/* What the message carries, on the controls' line at the left; cut short rather than pushing send away. */
.composer-context {
  flex: 0 1 auto;
  max-width: 60%;
  min-width: 0;
}
.composer-context:empty {
  display: none;
}
.composer-actions {
  display: flex;
  flex-shrink: 0;
  gap: 6px;
  margin-inline-start: auto;
}
.composer-button {
  display: grid;
  place-items: center;
  width: var(--composer-control);
  height: var(--composer-control);
  flex-shrink: 0;
  border: 0;
  border-radius: var(--radius-full);
  background: var(--el-color-primary);
  color: var(--on-primary);
  cursor: pointer;
  transition:
    background-color var(--transition-fast),
    opacity var(--transition-fast);
}
.composer-button:hover:not(:disabled) {
  background: var(--brand-primary-hover);
}
.composer-button:disabled {
  background: var(--el-fill-color);
  color: var(--el-text-color-disabled);
  cursor: default;
}
.composer-button.stop {
  background: var(--el-text-color-primary);
  color: var(--el-bg-color);
}
.composer-button:focus-visible,
.composer-fold:focus-visible,
.composer-unfold:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}
.composer-unfold:focus-visible {
  outline-offset: 3px;
}
</style>
