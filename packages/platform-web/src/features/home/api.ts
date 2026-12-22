import {
  homeApplicationOpenedSchema,
  homeDashboardsSchema,
  homeFavoritesSchema,
  homePanelPreferenceSchema,
  homePanelResponseSchema,
  homeStateSchema,
  type HomeItemRef,
} from "@ontomato/contracts/platform-home";
import { assistantAgentListSchema } from "@ontomato/contracts/assistant-chat";
import { nodeApiGet, nodeApiPost, nodeApiPut } from "@ontomato/platform-core";
export const HOME_PREFERENCES_CHANGED='ontomato:home-preferences-changed';
/** The reader's favourites changed outside the page (reordered in the rail): a shown page reads them again. */
export const FAVORITES_CHANGED='ontomato:favorites-changed';

/** The reader's own chosen home panel in the current domain, or null when using the built-in default workspace. */
export async function readHomePanel() {
  return homePanelResponseSchema.parse(await nodeApiGet("/platform/home/panel"));
}

/** Updates or clears (`null`) the reader's custom home panel preference and notifies mounted home views. */
export async function saveHomePanel(homePanelId: string | null) {
  const saved = homePanelPreferenceSchema.parse(await nodeApiPut("/platform/home/panel", { homePanelId }));
  window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
  return saved;
}

/** The reader's own home state in the current domain: their choices and when they last used each item. */
export async function readHomeState() {
  return homeStateSchema.parse(await nodeApiGet("/platform/home"));
}

/** Replaces the reader's favourites, in their order; the answer is the order the server kept. */
export async function saveFavorites(items: HomeItemRef[]) {
  const saved=homeFavoritesSchema.parse(await nodeApiPut("/platform/home/favorites", { items })).items;
  window.dispatchEvent(new Event(FAVORITES_CHANGED));
  return saved;
}

/** The agents a conversation of the application offers the reader, as its own agent list gives them. */
export async function readConversationAgents(applicationId: string) {
  const query = new URLSearchParams({ applicationId });
  return assistantAgentListSchema.parse(await nodeApiGet(`/assistant/agents?${query}`)).agents;
}

/** Replaces the dashboards the home shows, in tab order. */
export async function saveDashboards(ids: string[]) {
  return homeDashboardsSchema.parse(await nodeApiPut("/platform/home/dashboards", { ids })).ids;
}

/** Records that the reader opened an application now; the time is the server's. */
export async function recordApplicationOpened(applicationId: string) {
  return homeApplicationOpenedSchema.parse(
    await nodeApiPost(`/platform/home/applications/${encodeURIComponent(applicationId)}/open`, {}),
  );
}
