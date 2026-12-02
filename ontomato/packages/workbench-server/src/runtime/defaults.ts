import type { Locale } from "../i18n/index";

/** Each edition's local runtime defaults, installed by the app before startup; the shared package embeds neither edition's values. */
export interface RuntimeDefaults {
  postgresFallback: string;
  /** Optional legacy fallback for core workbench builds; platform builds follow APP_DEFAULT_LOCALE via i18n. */
  requestLocaleFallback?: Locale;
}


let installed: RuntimeDefaults | null = null;

export function installRuntimeDefaults(defaults: RuntimeDefaults): void {
  installed = defaults;
}

export function runtimeDefaults(): RuntimeDefaults {
  if (!installed) throw new Error("Workbench runtime defaults are not installed");
  return installed;
}
