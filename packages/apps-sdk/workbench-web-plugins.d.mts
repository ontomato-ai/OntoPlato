import type { PluginOption } from "vite";

export function workbenchBrowserPlugins(
  options?: {
    entryRecovery?: (() => PluginOption) | null;
    additional?: readonly PluginOption[];
  },
): PluginOption[];
