import { h, render, type App } from "vue";
import ApiKeysDialog from "./ApiKeysDialog.vue";

/**
 * Opens the account's own API keys over the current page with the app's plugins and provides (text, Element Plus, the
 * platform host); the dialog unmounts once it has closed.
 */
export function openApiKeysDialog(app: App) {
  const container = document.body.appendChild(document.createElement("div"));
  const dialog = h(ApiKeysDialog, {
    onClosed: () => {
      render(null, container);
      container.remove();
    },
  });
  dialog.appContext = app._context;
  render(dialog, container);
}
