import { computed, onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";
import {
  clampComposerFloatPosition,
  composerFloatArea,
  currentComposerFloatPosition,
  draggedComposerFloatPosition,
  readComposerFabPosition,
  writeComposerFabPosition,
  type ComposerFloatPosition,
} from "./composer-float-position";

/** Page composers share the folded button's placement, even when the page supplies its own inquiry UI. */
export function useComposerFab(
  button: Ref<HTMLButtonElement | null>,
  open: () => void,
  placementOf: (button: HTMLButtonElement) => HTMLElement = element => element,
) {
  const position = ref<ComposerFloatPosition | null>(null);
  const dragging = ref(false);
  let area: HTMLElement | null = null;
  let drag: { pointerId: number; x: number; y: number; start: ComposerFloatPosition; target: HTMLElement } | null = null;
  let suppressClickUntil = 0;
  const style = computed(() => position.value
    ? { left: "auto", right: `${position.value.right}px`, bottom: `${position.value.bottom}px` }
    : undefined);
  const areaSize = () => ({ width: area?.clientWidth ?? 0, height: area?.clientHeight ?? 0 });
  const buttonSize = () => ({ width: button.value?.offsetWidth ?? 44, height: button.value?.offsetHeight ?? 44 });
  const clamp = (value: ComposerFloatPosition) => clampComposerFloatPosition(value, areaSize(), buttonSize());

  function sync() {
    if (!button.value || !area || drag) return;
    const placement = placementOf(button.value);
    if (getComputedStyle(placement).display === "none") return;
    const remembered = readComposerFabPosition();
    const next = clamp(remembered ?? position.value ?? currentComposerFloatPosition(placement, area));
    position.value = next;
    if (remembered && (next.right !== remembered.right || next.bottom !== remembered.bottom)) writeComposerFabPosition(next);
  }

  function move(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!dragging.value && Math.hypot(dx, dy) < 4) return;
    dragging.value = true;
    position.value = draggedComposerFloatPosition(drag.start, dx, dy, areaSize(), buttonSize());
  }

  function finish(event?: PointerEvent) {
    if (!drag || (event && event.pointerId !== drag.pointerId)) return;
    const { target } = drag;
    target.removeEventListener("pointermove", move);
    target.removeEventListener("pointerup", finish);
    target.removeEventListener("pointercancel", finish);
    target.removeEventListener("lostpointercapture", finish);
    drag = null;
    if (dragging.value && position.value) {
      position.value = clamp(position.value);
      writeComposerFabPosition(position.value);
      suppressClickUntil = performance.now() + 300;
    }
    dragging.value = false;
  }

  function startDrag(event: PointerEvent) {
    if (drag || !button.value || (event.pointerType === "mouse" && event.button !== 0)) return;
    const target = button.value;
    area = composerFloatArea(placementOf(target));
    sync();
    const start = position.value ?? currentComposerFloatPosition(placementOf(target), area);
    drag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, start, target };
    target.setPointerCapture(event.pointerId);
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", finish);
    target.addEventListener("pointercancel", finish);
    target.addEventListener("lostpointercapture", finish);
  }

  const sizer = new ResizeObserver(sync);
  watch(button, (element) => {
    finish();
    sizer.disconnect();
    area = element ? composerFloatArea(placementOf(element)) : null;
    position.value = null;
    if (area) sizer.observe(area);
    sync();
  }, { flush: "post" });

  onMounted(() => window.addEventListener("resize", sync));
  onBeforeUnmount(() => {
    sizer.disconnect();
    finish();
    window.removeEventListener("resize", sync);
  });

  function activate() {
    if (performance.now() >= suppressClickUntil) open();
  }

  return { dragging, style, startDrag, activate };
}
