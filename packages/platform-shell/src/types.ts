import type { Component } from "vue";
/** One application in the platform rail. */
export interface PlatformApp {
  /** The row's own key: an application's id, or an agent's row id the host chose. */
  id: string;
  /** Shown beside the icon when the rail is expanded; the icon alone when collapsed. */
  label: string;
  /** Icon name from the shell's curated set (see icons.ts), or the icon component itself (an agent's avatar icon). */
  icon: string | Component;
  /** The application was published from App Builder. */
  built?: boolean;
  /** The row's rail section. Absent means `apps`. */
  rail?: PlatformRailSection;
  /**
   * The reader put this row here (one of their favorites), not the platform or the domain: it can be dragged among the
   * other personal rows of its section, and those beyond the first five fold under "More".
   */
  personal?: boolean;
  /** The row is this tab's temporary row for something open that is not on the rail. */
  temporary?: boolean;
  /**
   * An external application's fixed address; it opens in a new tab and is never the current application.
   */
  href?: string;
  /**
   * An external application the host must resolve first (a signed jump): called on click, and it opens the target in a
   * new tab itself. Either `href` or `open`, like the platform navigation's links.
   */
  open?: () => void;
  /**
   * External link URL (`?standalone=1`) for opening this application directly in a standalone tab from the expanded
   * rail; absent when standalone open is disabled or for external-link applications.
   */
  standaloneHref?: string;
  /** Declared but not built yet; shown disabled with this hint rather than hidden. */
  unavailableHint?: string;
}

/**
 * The rail's sections, top to bottom: the platform's navigation, the applications, the agents, the tools (builders,
 * ontology and operations), and settings at the foot. Only a divider separates them; none carries a name.
 */
export type PlatformRailSection = "top" | "applications" | "agents" | "apps" | "bottom";

export interface PlatformShortcutReadFailure {
  reason: string;
  label: string;
  retry(): void;
}

/** The signed-in account in the rail's footer; null in editions without sign-in. */
export interface PlatformAccount {
  userName: string;
  signOut(): void;
  /** Opens the account's own API keys; the host owns the dialog. Without it the menu has no API key row. */
  openApiKeys?(): void;
  /** Opens the share links management panel (`/home/share-links`); without it the menu has no My shares row. */
  openShareLinks?(): void;
}

/** Theme and language, owned by the host; the account menu changes them. */
export interface PlatformPreferences {
  /** Supported locales; one entry means no language choice and no language row. */
  readonly locales: readonly string[];
  readonly locale: string;
  setLocale(locale: string): void;
  readonly theme: "light" | "dark";
  setTheme(theme: "light" | "dark"): void;
}

export type {
  AppMenuGroup,
  AppMenuIcon,
  AppMenuItem,
  PlatformIcon,
  PlatformPanelGroup,
  PlatformPanelPage,
} from "@ontomato/foundation-ui/navigation";

/** Fixed text the shell draws; the host supplies it from its own i18n. */
/**
 * The edition's brand: its name, and its mark as an image when it has one, with a version for the dark theme when the
 * light one does not read there. Image addresses are relative to the page, so they follow the deployment's prefix.
 */
export interface PlatformBrand {
  name: string;
  logo?: string;
  /** The mark on the dark theme; without one the dark theme shows `logo` too. */
  logoDark?: string;
}

export interface PlatformShellLabels {
  /** The page header's "more" button and rail overflow toggle. */
  more: string;
  /** Label for collapsing an expanded list in the rail. */
  collapse?: string;
  /** Name of the control that expands the rail. */
  expandRail: string;
  /** Name of the control that collapses the rail. */
  collapseRail: string;
  /** Accessible name of the rail's navigation landmark. */
  applications: string;
  home?: string;
  builtApplication?: string;
  /**
   * The product's name on the rail (`Ontomato`). It is the product the applications belong to, not any one application's
   * former name.
   */
  brand: string;
  /** Accessible name of the account menu's trigger. */
  account: string;
  language: string;
  theme: { light: string; dark: string };
  /** The account menu's row that opens the account's own API keys. */
  apiKeys: string;
  signOut: string;
  /** Accessible name of the mark on rows that open in a new tab; without it the mark is decorative. */
  opensInNewTab?: string;
  /** Accessible name and tooltip of the expanded-rail button that opens an application in a standalone tab. */
  openStandalone?: string;
  /** Accessible name and label of the application frame button that opens the share link dialog. */
  share?: string;
  /** Label of the account menu shortcut that opens the share links management panel. */
  myShares?: string;
  /** Accessible name and tooltip of the button that pins a temporary row into the reader's favorites. */
  pinToRail?: string;
  /** Accessible name and tooltip of the button that unpins a personal row and removes its favorite. */
  unpinFromRail?: string;
  /** The application panel's navigation landmark. */
  pages: string;
  /** The page header's own actions: shown only for a page that hands over a draft. */
  save: string;
  discard: string;
  unsavedChanges: string;
}
