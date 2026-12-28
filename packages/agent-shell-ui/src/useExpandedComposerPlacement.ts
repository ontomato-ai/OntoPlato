import { computed, onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";
import {
  clampComposerFloatPosition,
  composerFloatArea,
  currentComposerFloatPosition,
  draggedComposerFloatPosition,
  readComposerPosition,
  writeComposerPosition,
  type ComposerFloatPosition,
} from "./composer-float-position";

/** Expanded page composers share a position measured from the dock's lower right. */
export function useExpandedComposerPlacement(
  dock: Ref<HTMLElement | null>,
  box: Ref<HTMLElement | null>,
  active: Readonly<Ref<boolean>>,
) {
  const position = ref<ComposerFloatPosition | null>(null);
  const height = ref(0);
  const dragging = ref(false);
  let boundary: HTMLElement | null = null;
  let drag: { pointerId: number; x: number; y: number; start: ComposerFloatPosition; target: HTMLElement } | null = null;

  const style = computed(() => active.value && position.value
    ? { right: `${position.value.right}px`, bottom: `${position.value.bottom}px` }
    : undefined);
  const areaSize = () => ({
    width: dock.value?.clientWidth ?? 0,
    height: dock.value && boundary
      ? Math.max(0, dock.value.getBoundingClientRect().bottom - boundary.getBoundingClientRect().top)
      : 0,
  });
  const boxSize = () => ({ width: box.value?.offsetWidth ?? 0, height: box.value?.offsetHeight ?? 0 });
  function clamp(value: ComposerFloatPosition) {
    const area = areaSize();
    const part = boxSize();
    return area.width > 0 && area.height > 0 && part.width > 0 && part.height > 0
      ? clampComposerFloatPosition(value, area, part)
      : value;
  }

  function sync() {
    if (!active.value || !dock.value || !box.value || drag) return;
    height.value = Math.ceil(box.value.offsetHeight);
    const remembered = readComposerPosition();
    position.value = remembered ? clamp(remembered) : null;
    if (remembered && position.value &&
      (position.value.right !== remembered.right || position.value.bottom !== remembered.bottom)) {
      writeComposerPosition(position.value);
    }
  }

  function move(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!dragging.value && !dx && !dy) return;
    dragging.value = true;
    position.value = draggedComposerFloatPosition(drag.start, dx, dy, areaSize(), boxSize());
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
      writeComposerPosition(position.value);
    }
    dragging.value = false;
  }

  function startDrag(event: PointerEvent) {
    if (!active.value || !dock.value || !box.value || drag ||
      (event.pointerType === "mouse" && event.button !== 0)) return;
    event.preventDefault();
    sync();
    const target = event.currentTarget as HTMLElement;
    const start = position.value ?? currentComposerFloatPosition(box.value, dock.value);
    drag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, start, target };
    target.setPointerCapture(event.pointerId);
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", finish);
    target.addEventListener("pointercancel", finish);
    target.addEventListener("lostpointercapture", finish);
  }

  const sizer = new ResizeObserver(sync);
  watch([active, dock, box], ([enabled, root, element]) => {
    finish();
    sizer.disconnect();
    boundary = null;
    if (!enabled || !root || !element) return;
    boundary = composerFloatArea(root);
    sizer.observe(root);
    sizer.observe(boundary);
    sizer.observe(element);
    sync();
  }, { flush: "post" });
  onMounted(() => window.addEventListener("resize", sync));
  onBeforeUnmount(() => {
    finish();
    sizer.disconnect();
    window.removeEventListener("resize", sync);
  });

  return { height, style, dragging, startDrag };
}
