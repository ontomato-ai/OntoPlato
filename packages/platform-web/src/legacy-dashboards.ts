import type { LocationQuery, RouteLocationRaw } from "vue-router";
import { platformRoutes as routes } from "@ontomato/platform-shell/routes";

/**
 * The dashboards application is retired: personal boards on the home page replaced it, and no dashboard or card was carried
 * over. An old address must not pretend to land somewhere it never meant, so it opens the home page with a notice saying
 * which of three things happened; the home page shows it once and drops it from its address when dismissed.
 */
export const LEGACY_NOTICE_QUERY = "legacyNotice";
export const legacyDashboardNotices = ["dashboards-moved", "dashboard-retired", "dashboard-card-retired"] as const;
export type LegacyDashboardNotice = (typeof legacyDashboardNotices)[number];

const present = (value: LocationQuery[string] | undefined) =>
  (Array.isArray(value) ? value : [value]).some((item) => typeof item === "string" && item.trim() !== "");

/** A link to one card or one dashboard is told that thing no longer exists; a bare bookmark is told where boards are now. */
export function legacyDashboardNotice(query: LocationQuery, pathSegments: readonly string[] = []): LegacyDashboardNotice {
  if (present(query.cardId)) return "dashboard-card-retired";
  if (present(query.dashboardId) || pathSegments.some((segment) => segment.trim() !== "")) return "dashboard-retired";
  return "dashboards-moved";
}

export function legacyDashboardRedirect(query: LocationQuery, pathSegments: readonly string[] = []): RouteLocationRaw {
  return { path: routes.home.path, query: { [LEGACY_NOTICE_QUERY]: legacyDashboardNotice(query, pathSegments) } };
}

export function isLegacyDashboardNotice(value: unknown): value is LegacyDashboardNotice {
  return typeof value === "string" && (legacyDashboardNotices as readonly string[]).includes(value);
}
