import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import { AGENT_DEFINITION, APPLICATION } from "@ontomato/contracts/platform-object-types";
import { agentOpenAddress, applicationOpenAddress } from "@ontomato/contracts/platform-identity";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { resolveLocale, tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { readFavorites } from "../platform-home/service";
import type { ProductOwner } from "../product-governance/service-authentication";
import { APPLICATION_NAVIGATION_READ, applicationNavigationFactsSchema } from "../product-panels/application-catalogue";
import type { PanelReadRanges, PanelReadVisibility } from "../product-panels/java-panel-reads";
import { ownerReadRegistration } from "../product-panels/registered-data-read";

const GALLERY_EXCLUDED_APP_IDS = new Set(["home", "personal-workspace", "workplace", "application-gallery"]);
const GALLERY_RAIL_ORDER = ["top", "shortcuts", "builders", "apps", "bottom"] as const;
const logger = createLogger("application-catalogue");

type ApplicationGalleryParams = { category?: string; search?: string; favoritesOnly?: boolean };
export function applicationGalleryRead(
  owner: ProductOwner, viewer: AssistantCredentials, params: ApplicationGalleryParams,
) {
  const category = params.category ?? "all";
  const includeAgents = category === "all" || category === "agents";
  return {
    call: APPLICATION_NAVIGATION_READ,
    ...(includeAgents && { visibility: [{ kind: "AGENT", verbs: ["USE"] }] satisfies PanelReadVisibility[] }),
    async present(payload: unknown, ranges?: PanelReadRanges) {
      const catalog = applicationNavigationFactsSchema.parse(payload);
      const [agents, favoritesResult] = await Promise.all([
        includeAgents ? applicationGalleryAgents(owner, viewer, ranges) : [],
        readFavorites(owner).then(
          items => ({ ok: true as const, items }),
          error => ({ ok: false as const, error }),
        ),
      ]);
      const language = resolveLocale(viewer.locale);
      if (!favoritesResult.ok && params.favoritesOnly) {
        throw favoritesResult.error;
      }
      if (!favoritesResult.ok) {
        logger.warn(
          "Failed to read personal favorites for application gallery",
          favoritesResult.error instanceof Error
            ? favoritesResult.error
            : new Error(String(favoritesResult.error)),
        );
      }
      const favorites = favoritesResult.ok ? favoritesResult.items : [];
      const diagnostics = favoritesResult.ok
        ? undefined
        : [tForLocale(language, "panels.favorite.loadUnavailable")];
      const favoriteAppSet = new Set(favorites.filter(item => item.kind === "application").map(item => item.id));
      const favoriteAgentSet = new Set(favorites.filter(item => item.kind === "agent").map(item => item.id));
      const visibleApps = catalog.filter(app => !GALLERY_EXCLUDED_APP_IDS.has(app.id));
      const appsById = new Map(catalog.map(app => [app.id, app]));
      const enabledAgents = agents.filter(agent => agent.enabled && (
        agent.applicationId === "agents"
        || (agent.applicationId !== null && appsById.has(agent.applicationId))
      ));
      const queryText = params.search?.trim().toLocaleLowerCase() ?? "";

      const toAppRecord = (app: (typeof visibleApps)[number]): PanelRecord | undefined => {
        if (category !== "all" && app.category !== category) return undefined;
        const label = localizedApplicationText(app.names, language) ?? app.id;
        const description = localizedApplicationText(app.descriptions, language);
        if (queryText && !`${label}\n${description ?? ""}`.toLocaleLowerCase().includes(queryText)) {
          return undefined;
        }
        const openPath = applicationOpenAddress(app);
        return {
          primaryKey: app.id,
          className: APPLICATION,
          label,
          ...(description && { subtitle: description }),
          fields: {
            category: app.category,
            // Only applications reached through defaults or favorites can be pinned to the rail; the others always show.
            railFixed: app.rail !== "shortcuts",
            icon: app.icon,
            ...(favoritesResult.ok && { favorite: favoriteAppSet.has(app.id) }),
          },
          outputs: { openPath },
        };
      };

      const toAgentRecord = (agent: (typeof enabledAgents)[number]): PanelRecord | undefined => {
        const description = agent.description?.trim() || undefined;
        if (queryText && !`${agent.name}\n${description ?? ""}`.toLocaleLowerCase().includes(queryText)) {
          return undefined;
        }
        const application = agent.applicationId === null || agent.applicationId === "agents"
          ? undefined
          : appsById.get(agent.applicationId);
        // Only an agent platform agent keeps its own conversation; app agents open their application's page.
        const railFixed = agent.applicationId !== "agents"
          && application !== undefined
          && application.rail !== "shortcuts";
        return {
          primaryKey: agent.id,
          className: AGENT_DEFINITION,
          label: agent.name,
          ...(description && { subtitle: description }),
          fields: {
            category: "agents",
            icon: agent.icon ?? "",
            railFixed,
            ...(favoritesResult.ok && !railFixed && { favorite: favoriteAgentSet.has(agent.id) }),
          },
          outputs: {
            openPath: agentOpenAddress(agent, application),
          },
        };
      };

      if (params.favoritesOnly) {
        const appById = new Map(visibleApps.map(app => [app.id, app]));
        const agentById = new Map(enabledAgents.map(agent => [agent.id, agent]));
        const rows: PanelRecord[] = [];
        for (const item of favorites) {
          if (item.kind === "application") {
            const app = appById.get(item.id);
            const record = app ? toAppRecord(app) : undefined;
            if (record) rows.push(record);
          } else if (item.kind === "agent") {
            const agent = agentById.get(item.id);
            const record = agent ? toAgentRecord(agent) : undefined;
            if (record) rows.push(record);
          }
        }
        return { rows, total: rows.length };
      }

      const orderedApps = GALLERY_RAIL_ORDER.flatMap(rail => visibleApps.filter(app => (app.rail ?? "apps") === rail));
      const appRecords = orderedApps.flatMap(app => {
        const record = toAppRecord(app);
        return record ? [record] : [];
      });
      const agentRecords = enabledAgents.flatMap(agent => {
        const record = toAgentRecord(agent);
        return record ? [record] : [];
      });
      const rows = [...appRecords, ...agentRecords];
      return {
        rows,
        total: rows.length,
        ...(diagnostics && { diagnostics }),
      };
    },
  };
}

async function applicationGalleryAgents(owner: ProductOwner, viewer: AssistantCredentials, ranges?: PanelReadRanges) {
  const range = ranges?.AGENT?.USE;
  if (!range) throw new HttpError(502, "The panel read owner did not provide AGENT/USE visibility", "PANEL_READ_OWNER_RESPONSE_INVALID");
  const { listAssistantAgentsInRange } = await import("../assistant/agents");
  return (await listAssistantAgentsInRange(owner, viewer, range, undefined, { allApplications: true })).agents;
}

export const applicationGalleryDataReadRegistration = ownerReadRegistration(
  APPLICATION, "available",
  ({ owner, credentials, params }) => applicationGalleryRead(owner, credentials, params),
);
