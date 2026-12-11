<script setup lang="ts">
import { computed, getCurrentInstance } from "vue";
import { panelAddress } from "@ontomato/contracts/panel-host";
import type { PlatformFieldReference } from "@ontomato/panel-runtime/core/platform-objects";
import { useEntryOpenable, type EntryTargetMap } from "./entry-navigation";

defineOptions({ name: "EntryLink" });

/**
 * Shared platform entry link: checks whether the target entry is openable by the current reader (using the loaded
 * navigation catalogue's `entryPaths`) and renders a clickable link/button when openable or plain non-clickable text
 * (or omits the control when `hideWhenUnavailable` is true) when not openable.
 */
const props = withDefaults(
  defineProps<{
    /** Target platform entry address (e.g. `"/permissions/roles/detail?selected=r1"` or `"/ontology/panels"`). */
    to?: string | null;
    /** Optional object reference (`{ className, primaryKey, label? }`) when linking to an object's entry. */
    reference?: PlatformFieldReference | null;
    /** Optional entry path override for `reference` (e.g. a panel's wired `detailPath`). */
    targetPath?: string | null;
    /** Optional per-type entry path overrides (`{ [className]: entryPath }`). */
    targetPaths?: EntryTargetMap | null;
    /** Display label used when the default slot is not provided. */
    label?: string;
    /** Visual presentation: `"link"` (inline link degrading to plain text) or `"button"` (action button). */
    appearance?: "link" | "button";
    /** Button visual style when `appearance="button"`. */
    buttonType?: "default" | "primary" | "text";
    /** Button height scale when `appearance="button"`. */
    buttonSize?: "default" | "small" | "large";
    /** When `true`, renders nothing instead of plain text when the target entry cannot be opened. */
    hideWhenUnavailable?: boolean;
    /** Disables interaction even when the target entry is openable. */
    disabled?: boolean;
    /** Calls `event.stopPropagation()` on click (useful inside clickable rows or cards). */
    stopPropagation?: boolean;
  }>(),
  {
    to: undefined,
    reference: undefined,
    targetPath: undefined,
    targetPaths: undefined,
    label: undefined,
    appearance: "link",
    buttonType: "default",
    buttonSize: "default",
    hideWhenUnavailable: false,
    disabled: false,
    stopPropagation: false,
  },
);

const emit = defineEmits<{
  /** Emitted when the reader activates an openable entry link. */
  navigate: [target: string | PlatformFieldReference];
}>();

const instance = getCurrentInstance();
const { panel, canOpen, resolveReferenceTarget, canOpenReference } = useEntryOpenable(() => props.targetPaths);

const EXTERNAL_PROTOCOL = /^(?:https?:|mailto:|tel:)/i;

const resolvedAddress = computed<string | null>(() => {
  const direct = typeof props.to === "string" ? props.to.trim() : "";
  if (direct) return direct;
  if (!props.reference) return null;
  const basePath = resolveReferenceTarget(props.reference, props.targetPath);
  if (!basePath) return null;
  if (props.reference.primaryKey) {
    return panelAddress(basePath, { selected: props.reference.primaryKey });
  }
  return basePath;
});

const isOpenable = computed<boolean>(() => {
  const direct = typeof props.to === "string" ? props.to.trim() : "";
  if (direct) return canOpen(direct);
  if (props.reference) return canOpenReference(props.reference, props.targetPath);
  return false;
});

const isInteractive = computed<boolean>(() => isOpenable.value && !props.disabled);

const displayLabel = computed<string>(() => {
  if (props.label !== undefined) return props.label;
  if (props.reference) return props.reference.label || props.reference.primaryKey;
  return "";
});

const linkHref = computed<string | undefined>(() => {
  const address = resolvedAddress.value;
  if (!address || props.disabled) return undefined;
  if (EXTERNAL_PROTOCOL.test(address)) return address;
  return address.startsWith("/") ? `#${address}` : undefined;
});

function hasNavigateListener(): boolean {
  const vnodeProps = instance?.vnode.props;
  return Boolean(vnodeProps && ("onNavigate" in vnodeProps && vnodeProps.onNavigate));
}

function isPlainActivation(event: MouseEvent): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

function handleAnchorClick(event: MouseEvent): void {
  if (!isInteractive.value) {
    event.preventDefault();
    return;
  }
  if (props.stopPropagation) event.stopPropagation();
  // Allow modifier clicks (Ctrl/Cmd/Shift) to open the real hash/external href in a new tab/window natively.
  if (!isPlainActivation(event) && linkHref.value) return;
  event.preventDefault();
  handleClick(event);
}

function handleClick(event: MouseEvent): void {
  if (!isInteractive.value) return;
  if (props.stopPropagation) event.stopPropagation();
  const payload = props.reference ?? resolvedAddress.value;
  if (!payload) return;
  if (hasNavigateListener()) {
    emit("navigate", payload);
    return;
  }
  const address = resolvedAddress.value;
  if (!address) return;
  if (EXTERNAL_PROTOCOL.test(address)) {
    if (typeof window !== "undefined") {
      window.open(address, "_blank", "noopener,noreferrer");
    }
    return;
  }
  if (panel) {
    void panel.navigate(address).catch(() => undefined);
  }
}
</script>

<template>
  <a
    v-if="isOpenable && appearance === 'link' && linkHref"
    :href="linkHref"
    class="sdk-entry-link sdk-object-ref-link"
    :target="EXTERNAL_PROTOCOL.test(linkHref) ? '_blank' : undefined"
    :rel="EXTERNAL_PROTOCOL.test(linkHref) ? 'noopener noreferrer' : undefined"
    @click="handleAnchorClick"
  >
    <slot>{{ displayLabel }}</slot>
  </a>
  <button
    v-else-if="isOpenable"
    type="button"
    :class="
      appearance === 'button'
        ? ['sdk-entry-link-button', `is-${buttonType}`, `is-size-${buttonSize}`]
        : ['sdk-entry-link', 'sdk-object-ref-link']
    "
    :disabled="disabled"
    @click="handleClick"
  >
    <slot>{{ displayLabel }}</slot>
  </button>
  <span v-else-if="!hideWhenUnavailable" class="sdk-entry-link-text">
    <slot>{{ displayLabel }}</slot>
  </span>
</template>

<style scoped>
.sdk-entry-link {
  display: inline;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--brand-link, var(--el-color-primary));
  font: inherit;
  text-align: start;
  text-decoration: none;
  cursor: pointer;
}

.sdk-entry-link:hover:not(:disabled) {
  text-decoration: underline;
}

.sdk-entry-link:focus-visible {
  outline: 2px solid var(--brand-link, var(--el-color-primary));
  outline-offset: 2px;
  border-radius: 2px;
}

.sdk-entry-link:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.sdk-entry-link-text {
  display: inline;
  color: inherit;
  font: inherit;
}

.sdk-entry-link-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: var(--control-height, 32px);
  padding: 0 14px;
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-sm, 6px);
  background: var(--el-bg-color);
  color: var(--el-text-color-primary);
  font-family: var(--font-sans);
  font-size: var(--text-sm, 13px);
  font-weight: var(--font-medium, 500);
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color var(--transition-fast), border-color var(--transition-fast), color var(--transition-fast);
}

.sdk-entry-link-button.is-size-small {
  min-height: 26px;
  padding: 0 10px;
  font-size: var(--text-xs, 12px);
}

.sdk-entry-link-button.is-size-large {
  min-height: 38px;
  padding: 0 18px;
  font-size: var(--text-base, 14px);
}

.sdk-entry-link-button.is-default:hover:not(:disabled) {
  border-color: var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
}

.sdk-entry-link-button.is-primary {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary);
  color: #fff;
}

.sdk-entry-link-button.is-primary:hover:not(:disabled) {
  border-color: var(--el-color-primary-light-3);
  background: var(--el-color-primary-light-3);
}

.sdk-entry-link-button.is-text {
  border-color: transparent;
  background: transparent;
  color: var(--el-color-primary);
  padding: 0 6px;
}

.sdk-entry-link-button.is-text:hover:not(:disabled) {
  background: var(--el-color-primary-light-9);
}

.sdk-entry-link-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
</style>
