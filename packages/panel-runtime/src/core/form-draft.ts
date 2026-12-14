import { computed, toValue, type ComputedRef, type MaybeRefOrGetter } from "vue";
import type { PageHeaderDraft } from "./page-header-types";
import { usePanelContext } from "./context";

export interface UsePanelFormDraftOptions {
  /**
   * Optional reactive guard controlling whether the draft controls are shown (for example `() => detail.value.status === "ready"`).
   * Defaults to `true` whenever the form slot is mounted or holds a stashed unsaved draft on this panel instance.
   */
  when?: MaybeRefOrGetter<boolean>;
  /**
   * Whether clicking Discard asks the platform's confirmation dialog before restoring the owner baseline.
   * Defaults to `true`.
   */
  confirmDiscard?: boolean;
}

export interface PanelFormDraftControls extends PageHeaderDraft {
  /** Refreshes the owner's fields and validation for the current values, preserving unsaved edits. */
  refreshDraft(): Promise<void>;
}

/**
 * Binds one `ObjectForm` slot to `<page-header :draft="draft">`: returns `null` when `when` is false, when the form
 * slot is absent with no stashed draft, or when the form is not visible in the current view and has no unsaved edits.
 * Whenever the form is visible in the current view or holds unsaved edits (including while hidden on another tab or
 * stashed after unmount), exposes the header's draft controls and `refreshDraft()` wired straight to `instance.forms`.
 */
export function usePanelFormDraft(
  slot: MaybeRefOrGetter<string | null | undefined>,
  options?: UsePanelFormDraftOptions,
): ComputedRef<PanelFormDraftControls | null> {
  const { instance } = usePanelContext();
  const confirmDiscard = options?.confirmDiscard ?? true;

  return computed<PanelFormDraftControls | null>(() => {
    if (options?.when !== undefined && !toValue(options.when)) return null;
    const slotName = toValue(slot);
    if (!slotName) return null;
    const handle = instance.forms.handle(slotName);
    if (handle) {
      const dirty = handle.dirty.value;
      const visible = handle.visible ? handle.visible.value : true;
      if (!visible && !dirty) return null;
      return {
        dirty,
        saving: handle.submitting.value,
        canSave: handle.canSubmit.value,
        refreshDraft: () => handle.refreshDraft(),
        save: () => {
          // ObjectForm displays owner validation/refusal feedback inline on the form itself.
          void handle.submit().catch(() => undefined);
        },
        discard: () => {
          void handle.reset({ confirm: confirmDiscard });
        },
      };
    }
    if (instance.forms.hasStashedDraft(slotName)) {
      return {
        dirty: true,
        saving: false,
        canSave: false,
        refreshDraft: async () => {},
        save: () => {},
        discard: () => {
          void instance.forms.reset(slotName, { confirm: confirmDiscard });
        },
      };
    }
    return null;
  });
}
