import { nextTick, type VNode } from "vue";
import { ElMessageBox, type ElMessageBoxOptions } from "element-plus";

const CANCEL_CLASS = "ontomato-danger-confirm-cancel";
let confirmationSequence = 0;

export type DangerConfirmation = Promise<boolean> & {
  cancel: () => void;
};

function confirmationHost(appendTo: ElMessageBoxOptions["appendTo"]): ParentNode | null {
  if (typeof document === "undefined") return null;
  if (appendTo && typeof appendTo !== "string") return appendTo;
  if (typeof appendTo === "string") return document.querySelector(appendTo) ?? document.body;
  return document.body;
}

/**
 * Prompts the reader to confirm a destructive or lossy action (such as leaving unsaved edits or running an inspected
 * operation): the confirm button uses the danger tone and initial keyboard focus lands on Cancel so pressing Enter
 * never triggers the destructive action by accident.
 */
export function confirmDanger(
  message: string | VNode,
  title: string,
  options: Omit<ElMessageBoxOptions, "message" | "title"> = {},
): DangerConfirmation {
  let settled = false;
  let cancelRequested = false;
  const instanceClass = `${CANCEL_CLASS}-${++confirmationSequence}`;
  const host = confirmationHost(options.appendTo);
  const confirmButtonClass = ["el-button--danger", options.confirmButtonClass].filter(Boolean).join(" ");
  const cancelButtonClass = [CANCEL_CLASS, options.cancelButtonClass].filter(Boolean).join(" ");
  const customClass = [instanceClass, options.customClass].filter(Boolean).join(" ");
  const result = ElMessageBox.confirm(message, title, {
    type: "warning",
    // Hash-router browser Back fires `hashchange` right after `popstate`; Element Plus's default `closeOnHashChange`
    // calls `doClose()` without emitting an action, hiding the prompt and leaving its Promise unsettled forever.
    closeOnHashChange: false,
    ...options,
    confirmButtonType: "danger",
    confirmButtonClass,
    cancelButtonClass,
    customClass,
    autofocus: false,
  }).then(
    () => {
      settled = true;
      return true;
    },
    () => {
      settled = true;
      return false;
    },
  );
  // Element Plus FocusTrap focuses the dialog container in its nextTick after visible becomes true; moving focus to the
  // Cancel button right afterward ensures Enter cancels by default without fighting FocusTrap.
  void nextTick()
    .then(() => nextTick())
    .then(() => {
      if (settled || cancelRequested || typeof document === "undefined") return;
      const buttons = document.querySelectorAll<HTMLButtonElement>(`.${CANCEL_CLASS}`);
      const cancel = buttons[buttons.length - 1];
      if (cancel && !cancel.disabled) cancel.focus();
    });
  let cancelAttempts = 0;
  const clickCancel = () => {
    if (settled) return;
    const button = host?.querySelector<HTMLButtonElement>(`.${instanceClass} .${CANCEL_CLASS}`);
    if (!button) {
      if (++cancelAttempts < 4) void nextTick().then(clickCancel);
      return;
    }
    const elementHost = typeof HTMLElement !== "undefined" && host instanceof HTMLElement ? host : null;
    const restoreInert = elementHost?.inert === true;
    if (restoreInert) elementHost.inert = false;
    try {
      button.click();
    } finally {
      if (restoreInert) elementHost.inert = true;
    }
  };
  return Object.assign(result, {
    cancel: () => {
      if (settled || cancelRequested) return;
      cancelRequested = true;
      void nextTick().then(clickCancel);
    },
  });
}

export type UnsavedSwitchDecision = "save" | "discard" | "cancel";

/**
 * Prompts the reader before switching away from a form with unsaved edits, offering three distinct outcomes:
 * Save and switch (`"save"`), Discard changes (`"discard"`), or Cancel (`"cancel"`, via close button, Esc, or backdrop).
 */
export function confirmUnsavedSwitch(
  message: string | VNode,
  title: string,
  options: { saveButtonText: string; discardButtonText: string; appendTo?: ElMessageBoxOptions["appendTo"] },
): Promise<UnsavedSwitchDecision> {
  return ElMessageBox.confirm(message, title, {
    type: "warning",
    distinguishCancelAndClose: true,
    closeOnHashChange: false,
    confirmButtonText: options.saveButtonText,
    cancelButtonText: options.discardButtonText,
    ...(options.appendTo ? { appendTo: options.appendTo } : {}),
  }).then(
    () => "save" as const,
    (action: unknown) => (action === "cancel" ? "discard" as const : "cancel" as const),
  );
}
