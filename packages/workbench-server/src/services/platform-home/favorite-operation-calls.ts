import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { parseDashboardCardPrimaryKey } from "@ontomato/contracts/dashboard";
import type { FavoriteMoveDirection } from "@ontomato/contracts/platform-home";
import { AGENT_DEFINITION, AGENT_SESSION, APPLICATION, DASHBOARD, DASHBOARD_CARD } from "@ontomato/contracts/platform-object-types";
import { resolveLocale, tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { assistantStore } from "../assistant/store";
import { getOwnedDashboard } from "../dashboard/access";
import { readCustomerRecord } from "../ontology-model/customer-reads";
import { cleanSessionDisplayTitle } from "../product-panels/agent-session-panel";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import type { OwnerOperationCalls } from "../product-panels/owner-operation";
import { favoriteOperationText } from "./favorite-operation-locales";
import type { PanelOperationHost, PanelRecordTarget } from "../product-panels/server-operations";
import { isExcludedFavoriteApplication, resolveFavoriteObjectTitle } from "./panel-reads";
import { addFavoriteTarget, moveFavoriteTarget, removeFavoriteTarget } from "./service";

async function resolveTargetNameAndVerify(
  host: PanelOperationHost,
  objectType: string,
  primaryKey: string,
  suppliedTitle?: string,
): Promise<string> {
  const { owner, credentials } = host.executor;
  const language = resolveLocale(host.locale ?? credentials.locale);
  if (objectType === APPLICATION) {
    if (isExcludedFavoriteApplication(primaryKey)) {
      throw new HttpError(400, favoriteOperationText(language, "panels.productCatalog.favoriteNotAllowed"), "FAVORITE_NOT_ALLOWED");
    }
    const apps = await applicationCatalogueClient(credentials).navigation();
    const app = apps.find(entry => entry.id === primaryKey);
    if (!app) {
      throw new HttpError(404, tForLocale(language, "panels.productCatalog.applicationNotFound"), "NOT_FOUND");
    }
    return localizedApplicationText(app.names, language) ?? app.id;
  }
  if (objectType === AGENT_DEFINITION) {
    const { assistantService } = await import("../assistant/service");
    const { agents } = await assistantService.agents(owner, credentials);
    const agent = agents.find(entry => entry.id === primaryKey && entry.enabled);
    if (!agent) {
      throw new HttpError(404, tForLocale(language, "panels.agentDefinition.notFound"), "NOT_FOUND");
    }
    return agent.name;
  }
  if (objectType === DASHBOARD) {
    const detail = await getOwnedDashboard(owner.userId, owner.domainId, primaryKey);
    return detail.name;
  }
  if (objectType === DASHBOARD_CARD) {
    const { dashboardId, cardId } = parseDashboardCardPrimaryKey(primaryKey);
    const detail = await getOwnedDashboard(owner.userId, owner.domainId, dashboardId);
    for (const group of detail.groups) {
      const match = group.metrics.find(c => c.id === cardId) ?? group.charts.find(c => c.id === cardId);
      if (match) return match.name;
    }
    throw new HttpError(404, favoriteOperationText(language, "panels.favorite.cardNotFound"), "NOT_FOUND");
  }
  if (objectType === AGENT_SESSION) {
    const session = await assistantStore.session(primaryKey, owner);
    return cleanSessionDisplayTitle(session.title, tForLocale(language, "panels.agentSession.untitled"));
  }
  if (objectType.startsWith("platform:")) {
    throw new HttpError(400, favoriteOperationText(language, "panels.favorite.unsupportedType", { objectType }), "FAVORITE_TYPE_UNSUPPORTED");
  }
  const record = await readCustomerRecord(owner, credentials, objectType, primaryKey);
  const resolved = resolveFavoriteObjectTitle(primaryKey, suppliedTitle, record);
  if (!resolved.available) {
    throw new HttpError(404, favoriteOperationText(language, "panels.favorite.objectUnavailable"), "NOT_FOUND");
  }
  return suppliedTitle?.trim() || resolved.title;
}

async function resolveFavoriteDisplayLabel(host: PanelOperationHost, objectType: string, primaryKey: string): Promise<string> {
  try {
    return await resolveTargetNameAndVerify(host, objectType, primaryKey);
  } catch (error) {
    if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return primaryKey;
    throw error;
  }
}

export const favoriteOperationCalls: OwnerOperationCalls = {
  writes: {
    async addFavorite(host, target: PanelRecordTarget, input) {
      const title = await resolveTargetNameAndVerify(host, target.objectType, target.primaryKey, input.title as string | undefined);
      await addFavoriteTarget(host.executor.owner, { ...target, title }, host.locale);
    },
    removeFavorite: (host, target: PanelRecordTarget) => removeFavoriteTarget(host.executor.owner, target, host.locale),
    moveFavorite: (host, target: PanelRecordTarget, input) => moveFavoriteTarget(host.executor.owner, target, input.direction as FavoriteMoveDirection, host.locale),
  },
  labels: {
    favoriteLabel: (host, target) => resolveFavoriteDisplayLabel(host, target.objectType, target.primaryKey),
  },
};
