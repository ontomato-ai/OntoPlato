import type { Component } from "vue";

/**
 * An icon a navigation column shows: a name from the curated icon set, or a Vue component.
 */
export type PlatformIcon = string | Component;

/** One page of an application that only has pages; the host groups and orders them. */
export interface PlatformPanelPage {
  id: string;
  label: string;
  icon?: PlatformIcon;
  /** Shown disabled with this hint (a page the application has not taken over yet). */
  unavailableHint?: string;
}

/** A group of pages in the application's column; a group without a label lists its pages under no heading. */
export interface PlatformPanelGroup {
  key: string;
  label?: string;
  pages: readonly PlatformPanelPage[];
}

/** Icon shown beside an application menu row: a curated platform icon key or a Vue component. */
export type AppMenuIcon = PlatformIcon;

/** One entry in an application menu column. */
export interface AppMenuItem {
  /** Stable identifier of the entry (typically its route path). */
  id: string;
  /** Localized display label shown on the row. */
  label: string;
  /** Optional icon key from the platform's curated icon set or a Vue icon component. */
  icon?: AppMenuIcon;
  /** When set, renders the row disabled with this tooltip hint instead of clickable. */
  unavailableHint?: string;
}

/** A group of entries in an application menu column; omit `label` for an untitled section. */
export interface AppMenuGroup {
  /** Stable group key. */
  key: string;
  /** Optional section heading shown above the group's entries. */
  label?: string;
  /** Entries in display order. */
  items: readonly AppMenuItem[];
}
