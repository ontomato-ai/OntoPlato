export declare const BUILTIN_PANELS_ROOT: string;

export declare const BUILTIN_PANEL_DOMAINS: readonly [
  "ontology",
  "governance",
  "settings",
  "ops",
  "workspace",
  "agents",
  "schedules",
];

export interface BuiltinPanelEntry {
  domain: string;
  name: string;
  relative: string;
  dir: string;
}

export declare function listBuiltinPanels(root?: string): BuiltinPanelEntry[];
export declare function builtinPanelDir(name: string): string;
export declare function builtinPanelFile(name: string, file: string): string;
