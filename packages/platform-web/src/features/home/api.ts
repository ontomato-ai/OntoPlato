import {
  homeApplicationOpenedSchema,
  homeFavoritesSchema,
  homeStateSchema,
  type HomeItemRef,
} from "@ontomato/contracts/platform-home";
import { assistantAgentListSchema } from "@ontomato/contracts/assistant-chat";
import { nodeApiGet, nodeApiPost, nodeApiPut } from "@ontomato/platform-core";
/** What the home and the rail show of the reader's applications or favourites changed: shown views read them again. */
export const HOME_PREFERENCES_CHANGED='ontomato:home-preferences-changed';
/** The reader's favourites changed outside the page (reordered in the rail): a shown page reads them again. */
export const FAVORITES_CHANGED='ontomato:favorites-changed';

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

/** Records that the reader opened an application now; the time is the server's. */
export async function recordApplicationOpened(applicationId: string) {
  return homeApplicationOpenedSchema.parse(
    await nodeApiPost(`/platform/home/applications/${encodeURIComponent(applicationId)}/open`, {}),
  );
}
