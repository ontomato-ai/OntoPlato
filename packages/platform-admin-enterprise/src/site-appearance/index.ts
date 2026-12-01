import { z } from "zod";

export const siteTabAppearanceSchema = z.object({
  title: z.string().trim().max(60),
  favicon: z.string().max(100_000),
}).strict();
export type SiteTabAppearance = z.infer<typeof siteTabAppearanceSchema>;

interface DefaultTabAppearance {
  title: string;
  iconHref: string;
  iconType: string;
}

let defaults: DefaultTabAppearance | null = null;

function captureDefaults(): DefaultTabAppearance {
  if (defaults) return defaults;
  const existingIcon = document.head?.querySelector<HTMLLinkElement>('link[rel~="icon"]');
  defaults = {
    title: document.title,
    iconHref: existingIcon?.getAttribute("href") || "",
    iconType: existingIcon?.getAttribute("type") || "",
  };
  return defaults;
}

/** The edition default captured from index.html, for preview and empty-value rendering. */
export function getDefaultSiteTabAppearance(): SiteTabAppearance {
  const captured = captureDefaults();
  return { title: captured.title, favicon: captured.iconHref };
}

function renderSiteTabAppearance(appearance: SiteTabAppearance): void {
  const captured = captureDefaults();
  document.title = appearance.title.trim() || captured.title;
  document.head.querySelectorAll('link[rel~="icon"]').forEach((node) => node.remove());
  const link = document.createElement("link");
  link.rel = "icon";
  if (appearance.favicon) link.type = "image/png";
  else if (captured.iconType) link.type = captured.iconType;
  link.href = appearance.favicon || captured.iconHref;
  document.head.appendChild(link);
}

/** Applies a saved appearance to this document immediately after the console save succeeds. */
export function applySiteTabAppearance(appearance: SiteTabAppearance): void {
  renderSiteTabAppearance(siteTabAppearanceSchema.parse(appearance));
}

/** Public read used before sign-in; the response envelope is the data engine's usual R shape. */
export async function fetchSiteTabAppearance(apiBase: string): Promise<SiteTabAppearance> {
  const response = await fetch(`${apiBase.replace(/\/$/, "")}/data-query/platform/site-appearance`, {
    method: "GET",
    cache: "no-store",
    credentials: "omit",
    headers: { "X-Requested-With": "XMLHttpRequest" },
  });
  if (!response.ok) throw new Error(`Request failed: HTTP ${response.status}`);
  const envelope = z.object({ success: z.boolean().optional(), data: z.unknown() }).parse(await response.json());
  if (envelope.success === false) throw new Error("Request failed");
  return siteTabAppearanceSchema.parse(envelope.data);
}

/** Startup hook: apply the saved appearance when it arrives; the static edition defaults remain when the read fails. */
export async function loadAndApplySiteTabAppearance(apiBase: string): Promise<void> {
  captureDefaults();
  try {
    renderSiteTabAppearance(await fetchSiteTabAppearance(apiBase));
  } catch {
    // The sign-in page must not be blocked by a cosmetic read; the console reports read failures explicitly.
  }
}

/** Test-only reset of the captured document defaults. */
export function resetSiteTabAppearanceStateForTest(): void {
  defaults = null;
}
