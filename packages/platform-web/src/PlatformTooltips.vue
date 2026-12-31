<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from "vue";
import { ElTooltip } from "element-plus/es/components/tooltip/index";
import { actionTooltipProps } from "@ontomato/foundation-ui/overlay";

type TooltipAnchor = HTMLElement | SVGElement;

const anchor = shallowRef<TooltipAnchor>();
const overlayRoot = shallowRef<HTMLElement>();
const content = ref("");
const visible = ref(false);
let observer: MutationObserver;
let timer: ReturnType<typeof setTimeout> | undefined;
let hovered: TooltipAnchor | undefined;
let focused: TooltipAnchor | undefined;
let previousDescription: string | null = null;
const tooltipId = "ontoplato-platform-tooltip";
const selector = "[data-tooltip]";
const legacySelector = "[title]:not(iframe):not(frame):not(link):not(style):not(script)";

function migrateTitle(element: Element) {
  const title = element.getAttribute("title");
  if (title === null || !element.matches(legacySelector)) return;
  element.removeAttribute("title");
  if (title.trim()) element.setAttribute("data-tooltip", title);
  else element.removeAttribute("data-tooltip");
  // An icon-only button may have used its native title as its accessible name.
  if (title.trim() && element.matches("button, a[href], [role=button]") &&
      !element.hasAttribute("aria-label") && !element.hasAttribute("aria-labelledby") && !element.textContent?.trim())
    element.setAttribute("aria-label", title);
}
function migrateTree(node: Node) {
  if (!(node instanceof Element)) return;
  migrateTitle(node);
  for (const element of node.querySelectorAll(legacySelector)) migrateTitle(element);
}
function trigger(target: EventTarget | null) {
  const element = target instanceof Element ? target.closest(selector) : null;
  return element instanceof HTMLElement || element instanceof SVGElement ? element : undefined;
}
function hide() {
  clearTimeout(timer);
  visible.value = false;
  if (anchor.value) {
    const descriptions = (anchor.value.getAttribute("aria-describedby") ?? "").split(/\s+/).filter(id => id && id !== tooltipId);
    if (descriptions.length) anchor.value.setAttribute("aria-describedby", descriptions.join(" "));
    else if (previousDescription === null) anchor.value.removeAttribute("aria-describedby");
  }
  anchor.value = undefined;
  previousDescription = null;
}
function tooltipText(element?: TooltipAnchor) {
  const text = element?.dataset.tooltip?.trim();
  const overflowSelector = element?.dataset.tooltipOverflow;
  if (!overflowSelector) return text;
  const label = element.querySelector<HTMLElement>(overflowSelector);
  return label && (label.getAttribute("aria-hidden") === "true" || label.scrollWidth > label.clientWidth)
    ? text
    : undefined;
}
function update() {
  const next = hovered ?? focused;
  const text = tooltipText(next);
  if (next === anchor.value && text === content.value) return;
  hide();
  if (!next || !next.dataset.tooltip?.trim() || !next.isConnected) return;
  if (next.closest("[aria-describedby]")?.getAttribute("aria-describedby")?.split(/\s+/)
      .some(id => document.getElementById(id)?.getAttribute("role") === "tooltip")) return;
  timer = setTimeout(async () => {
    if (!next.isConnected || (hovered ?? focused) !== next) return;
    const currentText = tooltipText(next);
    if (!currentText) return;
    overlayRoot.value = next.closest<HTMLElement>("dialog[open]") ?? document.body;
    anchor.value = next;
    content.value = currentText;
    await nextTick();
    if (anchor.value !== next) return;
    previousDescription = next.getAttribute("aria-describedby");
    next.setAttribute("aria-describedby", [previousDescription, tooltipId].filter(Boolean).join(" "));
    visible.value = true;
  }, actionTooltipProps.showAfter);
}
function pointerOver(event: PointerEvent) {
  if (event.pointerType === "touch") return;
  hovered = trigger(event.target);
  update();
}
function pointerOut(event: PointerEvent) {
  if (event.pointerType === "touch") return;
  hovered = trigger(event.relatedTarget);
  update();
}
function focusIn(event: FocusEvent) { focused = trigger(event.target); update(); }
function focusOut(event: FocusEvent) { focused = trigger(event.relatedTarget); update(); }
function onKey(event: KeyboardEvent) {
  if (event.key === "Escape") {
    focused = undefined;
    hovered = undefined;
    hide();
  }
}
function onPointerDown() { hovered = undefined; focused = undefined; hide(); }

onMounted(() => {
  migrateTree(document.body);
  observer = new MutationObserver(mutations => {
    for (const mutation of mutations) {
      if (mutation.type === "attributes" && mutation.target instanceof Element) migrateTitle(mutation.target);
      for (const node of mutation.addedNodes) migrateTree(node);
    }
    if (hovered && !hovered.isConnected) hovered = undefined;
    if (focused && !focused.isConnected) focused = undefined;
    if (anchor.value && (!anchor.value.isConnected || tooltipText(anchor.value) !== content.value)) update();
  });
  observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["title", "data-tooltip"] });
  document.addEventListener("pointerover", pointerOver, true);
  document.addEventListener("pointerout", pointerOut, true);
  document.addEventListener("focusin", focusIn, true);
  document.addEventListener("focusout", focusOut, true);
  document.addEventListener("keydown", onKey, true);
  document.addEventListener("pointerdown", onPointerDown, true);
});
onBeforeUnmount(() => {
  observer?.disconnect();
  hide();
  document.removeEventListener("pointerover", pointerOver, true);
  document.removeEventListener("pointerout", pointerOut, true);
  document.removeEventListener("focusin", focusIn, true);
  document.removeEventListener("focusout", focusOut, true);
  document.removeEventListener("keydown", onKey, true);
  document.removeEventListener("pointerdown", onPointerDown, true);
});
</script>

<template>
  <ElTooltip
    v-if="anchor"
    v-bind="actionTooltipProps"
    :visible="visible"
    :virtual-ref="anchor"
    :append-to="overlayRoot"
    :popper-style="{ pointerEvents: 'none' }"
    :show-after="0"
    :hide-after="0"
    virtual-triggering
  >
    <template #content><span :id="tooltipId">{{ content }}</span></template>
  </ElTooltip>
</template>
