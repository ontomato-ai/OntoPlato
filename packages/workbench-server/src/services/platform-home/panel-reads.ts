import { readPersonalBoards } from "../personal-board/service";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import { panelAddress } from "@ontomato/contracts/panel-host";
import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import { personalBoardPath, favoriteTargetGroupSchema, type FavoriteTargetGroup, type HomePinnedObject } from "@ontomato/contracts/platform-home";
import { agentOpenAddress, applicationOpenAddress } from "@ontomato/contracts/platform-identity";
import { AGENT_DEFINITION, AGENT_SESSION, APPLICATION, FAVORITE, PERSONAL_BOARD } from "@ontomato/contracts/platform-object-types";
import { resolveLocale, tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import { HttpError } from "../../utils/errors";
import { assistantStore } from "../assistant/store";
import { customerObjectRecordCall, customerRecordFact } from "../ontology-model/customer-reads";
import type { ProductOwner } from "../product-governance/service-authentication";
import { cleanSessionDisplayTitle, formatShortDateTime, sessionOpenPath } from "../assistant/session-display";
import { APPLICATION_NAVIGATION_READ, applicationNavigationFactsSchema } from "../product-panels/application-catalogue";
import type { PanelReadRanges } from "../product-panels/java-panel-reads";
import {
  localReadRegistration,
  readyPayload,
  type RegisteredDataReadContext,
  type RegisteredDataReadPlan,
  type RegisteredDataReadRegistration,
} from "../product-panels/registered-data-read";
import { isFavoriteTarget, readAllFavoriteState } from "./service";

export function favoriteFieldLabels(locale?: string) {
  return {
    className: tForLocale(locale, "panels.favorite.className"),
    primaryKey: tForLocale(locale, "panels.favorite.primaryKey"),
    title: tForLocale(locale, "panels.favorite.title"),
  };
}

type FavoriteStatusParams = {
  object?: { className: string; primaryKey: string };
  objectType?: string;
  primaryKey?: string;
};

export async function readFavoriteStatus(
  owner: ProductOwner, locale: string | undefined, params: FavoriteStatusParams,
): Promise<PanelRecord> {
  const objectType = params.object?.className ?? params.objectType;
  const primaryKey = params.object?.primaryKey ?? params.primaryKey;
  if (!objectType || !primaryKey) {
    throw new HttpError(400, "Favorite status requires object or objectType and primaryKey", "INVALID_REQUEST");
  }
  const favorited = await isFavoriteTarget(owner, objectType, primaryKey);
  return {
    className: objectType,
    primaryKey,
    label: primaryKey,
    fields: {
      className: objectType,
      primaryKey,
      status: "",
    },
    fieldLabels: favoriteFieldLabels(locale),
    outputs: {
      favorited,
      className: objectType,
      primaryKey,
    },
  };
}

export const favoriteStatusRead = localReadRegistration(FAVORITE, "status", {
  read: (owner, _ranges, _facts, credentials, _key, params) =>
    readFavoriteStatus(owner, credentials.locale, params as FavoriteStatusParams),
});

const GALLERY_EXCLUDED_APP_IDS = new Set(["home", "personal-workspace", "workplace", "application-gallery"]);

export function isExcludedFavoriteApplication(id: string): boolean {
  return GALLERY_EXCLUDED_APP_IDS.has(id);
}

const favoriteText = (locale: string | undefined, key: string) => tForLocale(locale, `panels.favorite.${key}`);

function customerObjectOpenPath(className: string, primaryKey: string): string {
  return panelAddress("/home/object-detail", { selected: { className, primaryKey } });
}

function shouldInclude(group: FavoriteTargetGroup, candidate: FavoriteTargetGroup): boolean {
  if (group === "all") return true;
  if (group === "apps") return candidate === "applications" || candidate === "agents";
  return group === candidate;
}

export type FavoriteObjectResolution =
  | { kind: "ready"; title: string }
  | { kind: "unavailable" }
  | { kind: "error"; rawError: unknown; error: PlatformErrorBody };

function isUnavailableStatus(status: number): boolean {
  return status === 403 || status === 404;
}

function favoriteObjectTitle(primaryKey: string, recordLabel?: string) {
  return recordLabel?.trim() || primaryKey;
}

export function resolveFavoriteObjectTitle(
  primaryKey: string,
  result: ReturnType<typeof customerRecordFact>,
): FavoriteObjectResolution {
  if (!result.ok) {
    if (isUnavailableStatus(result.error.status)) return { kind: "unavailable" };
    return {
      kind: "error",
      rawError: result.error,
      error: normalizeErrorBody(result.error, { source: "java" }),
    };
  }
  return { kind: "ready", title: favoriteObjectTitle(primaryKey, result.record.label) };
}

function presentFavoriteObjectRows(
  objects: readonly HomePinnedObject[], resolutions: readonly FavoriteObjectResolution[], locale?: string,
): PanelRecord[] {
  const fieldLabels = favoriteFieldLabels(locale);
  const unavailableLabel = favoriteText(locale, "unavailable");
  return objects.map(({ className, primaryKey }, index) => {
    const resolved = resolutions[index]!;
    const canMoveUp = index > 0;
    const canMoveDown = index < objects.length - 1;
    if (resolved.kind === "error") {
      return {
        className, primaryKey, label: "", subtitle: className,
        fields: {
          className, primaryKey, favorite: true,
          canMoveUp, canMoveDown, unavailable: false,
        },
        fieldLabels,
        outputs: {
          openPath: "",
          favorited: true, canMoveUp, canMoveDown, unavailable: false,
        },
        error: resolved.error,
      };
    }
    const available = resolved.kind === "ready";
    const label = available ? resolved.title : primaryKey;
    return {
      className, primaryKey, label, subtitle: className,
      fields: {
        className, primaryKey, title: label,
        ...(!available ? { status: unavailableLabel } : {}),
        favorite: true,
        canMoveUp, canMoveDown, unavailable: !available,
      },
      ...(!available ? { tones: { status: "warning" as const } } : {}),
      fieldLabels,
      outputs: {
        openPath: available ? customerObjectOpenPath(className, primaryKey) : "",
        favorited: true, canMoveUp, canMoveDown, unavailable: !available,
      },
    };
  });
}

async function readFavoriteAgents(owner: ProductOwner, credentials: AssistantCredentials, visibility: PanelReadRanges | undefined) {
  const range = visibility?.AGENT?.USE;
  if (!range) throw new HttpError(502, "The panel read owner did not provide AGENT/USE visibility", "PANEL_READ_OWNER_RESPONSE_INVALID");
  const { listAssistantAgentsInRange } = await import("../assistant/agents");
  return (await listAssistantAgentsInRange(owner, credentials, range, undefined, { allApplications: true })).agents;
}

async function planFavoriteList({
  owner, credentials, params, cache,
}: RegisteredDataReadContext): Promise<RegisteredDataReadPlan> {
  const group = favoriteTargetGroupSchema.parse(params.targetGroup ?? "all");
  const needApps = shouldInclude(group, "applications");
  const needAgents = shouldInclude(group, "agents");
  const needSessions = shouldInclude(group, "sessions");
  const needObjects = shouldInclude(group, "objects");
  const initialState = needObjects
    ? await cache.read("favorite-state", () => readAllFavoriteState(owner)) as Awaited<ReturnType<typeof readAllFavoriteState>>
    : undefined;
  const objects = initialState?.pinnedObjects ?? [];

  return {
    reads: [
      {
        ...((needApps || needAgents) && { call: APPLICATION_NAVIGATION_READ }),
        ...(needAgents && { visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }] }),
      },
      ...objects.map(({ className, primaryKey }) => ({ call: customerObjectRecordCall(className, primaryKey) })),
    ],
    async present(results): Promise<PanelRecord[]> {
      const { payload, visibility } = readyPayload(results[0]!);
      const state = await cache.read("favorite-state", () => readAllFavoriteState(owner)) as Awaited<ReturnType<typeof readAllFavoriteState>>;
      const objectResolutions = objects.map(({ primaryKey }, index) =>
        resolveFavoriteObjectTitle(primaryKey, customerRecordFact(results[index + 1]!)));

      const { locale } = credentials;
      const language = resolveLocale(locale);
      const unavailableLabel = favoriteText(locale, "unavailable");
      const untitledSession = tForLocale(locale, "panels.agentSession.untitled");
      const fieldLabels = favoriteFieldLabels(locale);
      const rows: PanelRecord[] = [];

      const [catalog, agents, sessionsById] = await Promise.all([
        needApps || needAgents ? applicationNavigationFactsSchema.parse(payload) : [],
        needAgents ? readFavoriteAgents(owner, credentials, visibility) : Promise.resolve([]),
        needSessions && state.pinnedSessions.length > 0
          ? assistantStore.ownedSessionsByIds(owner, state.pinnedSessions)
          : Promise.resolve(new Map()),
      ]);

      if (needApps || needAgents) {
        const appsById = new Map(catalog.map(app => [app.id, app]));
        const agentsById = new Map(agents.filter(a => a.enabled).map(a => [a.id, a]));
        const filtered = state.favorites.filter(item =>
          (item.kind === "application" && needApps) || (item.kind === "agent" && needAgents),
        );
        filtered.forEach((item, index) => {
          const canMoveUp = index > 0;
          const canMoveDown = index < filtered.length - 1;
          if (item.kind === "application") {
            const app = appsById.get(item.id);
            const available = Boolean(app && !isExcludedFavoriteApplication(app.id));
            const label = app ? (localizedApplicationText(app.names, language) ?? app.id) : item.id;
            const description = app ? localizedApplicationText(app.descriptions, language) : undefined;
            const openPath = app ? applicationOpenAddress(app) : "";
            rows.push({
              className: APPLICATION,
              primaryKey: item.id,
              label: available ? label : item.id,
              ...(available && description ? { subtitle: description } : {}),
              fields: {
                className: APPLICATION,
                primaryKey: item.id,
                title: available ? label : item.id,
                ...(!available ? { status: unavailableLabel } : {}),
                icon: app?.icon ?? "app-window",
                category: app?.category ?? "",
                favorite: true,
                canMoveUp,
                canMoveDown,
                unavailable: !available,
              },
              ...(!available ? { tones: { status: "warning" as const } } : {}),
              fieldLabels,
              outputs: {
                openPath: available ? openPath : "",
                favorited: true,
                canMoveUp,
                canMoveDown,
                unavailable: !available,
              },
            });
          } else {
            const agent = agentsById.get(item.id);
            const available = Boolean(agent);
            const application = agent?.applicationId ? appsById.get(agent.applicationId) : undefined;
            const openPath = agent ? agentOpenAddress(agent, application) : "";
            rows.push({
              className: AGENT_DEFINITION,
              primaryKey: item.id,
              label: available ? agent!.name : item.id,
              ...(available && agent!.description ? { subtitle: agent!.description } : {}),
              fields: {
                className: AGENT_DEFINITION,
                primaryKey: item.id,
                title: available ? agent!.name : item.id,
                ...(!available ? { status: unavailableLabel } : {}),
                icon: agent?.icon ?? "",
                favorite: true,
                canMoveUp,
                canMoveDown,
                unavailable: !available,
              },
              ...(!available ? { tones: { status: "warning" as const } } : {}),
              fieldLabels,
              outputs: {
                openPath,
                favorited: true,
                canMoveUp,
                canMoveDown,
                unavailable: !available,
              },
            });
          }
        });
      }

      if (needSessions) {
        state.pinnedSessions.forEach((sessionId, index) => {
          const session = sessionsById.get(sessionId);
          const available = Boolean(session);
          const displayTitle = available ? cleanSessionDisplayTitle(session!.title, untitledSession) : sessionId;
          const subtitle = available
            ? [session!.agentName, formatShortDateTime(session!.updatedAt, language)].filter(Boolean).join(" · ")
            : "";
          rows.push({
            className: AGENT_SESSION,
            primaryKey: sessionId,
            label: displayTitle,
            ...(subtitle ? { subtitle } : {}),
            fields: {
              className: AGENT_SESSION,
              primaryKey: sessionId,
              title: displayTitle,
              ...(!available ? { status: unavailableLabel } : {}),
              agentId: session?.agentId ?? "",
              agentName: session?.agentName ?? "",
              updatedAt: session?.updatedAt ?? "",
              favorite: true,
              canMoveUp: index > 0,
              canMoveDown: index < state.pinnedSessions.length - 1,
              unavailable: !available,
            },
            ...(!available ? { tones: { status: "warning" as const } } : {}),
            fieldLabels,
            outputs: {
              openPath: available ? sessionOpenPath(session!.agentId, sessionId) : "",
              favorited: true,
              canMoveUp: index > 0,
              canMoveDown: index < state.pinnedSessions.length - 1,
              unavailable: !available,
            },
          });
        });
      }

      if (needObjects) {
        rows.push(...presentFavoriteObjectRows(objects, objectResolutions, locale));
      }

      return rows;
    },
  };
}

export const favoriteDataReadRegistrations: RegisteredDataReadRegistration[] = [
  { typeId: FAVORITE, method: "list", plan: planFavoriteList },
  favoriteStatusRead,
];

export const personalBoardDataReadRegistration = localReadRegistration(PERSONAL_BOARD, "list", {
  async read(owner, _visibility, _payload, credentials) {
    const { boards, selectedPanelId } = await readPersonalBoards({ owner, credentials });
    return boards.map(board => {
      const { panelId, name, description, groups, ...fields } = board;
      return {
        className: PERSONAL_BOARD, primaryKey: panelId, label: name, ...(description && { subtitle: description }),
        fields: { ...fields, name, groups: { kind: "json", value: groups ?? [] } },
        outputs: { openPath: board.available ? personalBoardPath(panelId) : "", scope: board.scope, layoutKind: board.layoutKind,
          selected: panelId === selectedPanelId, editable: board.editable, available: board.available },
      };
    });
  },
});
