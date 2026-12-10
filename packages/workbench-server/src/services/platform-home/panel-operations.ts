import { z } from "zod";
import { favoriteMoveDirectionSchema } from "@ontomato/contracts/platform-home";
import {
  ADD_FAVORITE, AGENT_DEFINITION, AGENT_SESSION, APPLICATION, DASHBOARD, DASHBOARD_CARD, FAVORITE,
  MOVE_FAVORITE, PRODUCT_PANEL, REMOVE_FAVORITE, RESET_HOME_PANEL, SET_HOME_PANEL,
} from "@ontomato/contracts/platform-object-types";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { catalogWriteRefusal } from "../product-panels/catalog-write-refusal";
import { platformHomeTargetLabel, saveHomePanel } from "./service";
import { readCurrentPanel } from "../product-panels/current";
import { favoriteOperationCalls } from "./favorite-operation-calls";
import { platformHomeOperationText } from "./operation-locales";
import type { PanelRecordTarget } from "../product-panels/server-operations";
import type { DeclaredOperation, OperationOwner } from "../product-panels/owner-operation";

const targetTypes = {
  platformTypes: [APPLICATION, AGENT_DEFINITION, DASHBOARD, DASHBOARD_CARD, AGENT_SESSION],
  customerObjects: true,
};

function favoriteOperation(
  id: string, name: string, input: z.ZodTypeAny, call: NonNullable<DeclaredOperation["call"]>, field: string, value: boolean, doneKey?: string,
): DeclaredOperation {
  return {
    id, objectType: FAVORITE, kind: "action", effect: "write", batch: false, permission: [],
    target: { source: "input", input: "target" }, targetTypes, targetErrorKey: "panels.favorite.invalidTarget",
    labelKey: "panels.favorite." + name, doneKey,
    inputSchema: cachedZodToRuntimeJsonSchema(input, { effectStrategy: "input" }),
    resultSchema: cachedZodToRuntimeJsonSchema(z.object({ [field]: z.literal(value) }).strict(), { effectStrategy: "input" }),
    call, targetLabelCall: "favoriteLabel",
    result: {
      value: { [field]: value }, objects: [{ from: "target" }], objectTypes: [FAVORITE], includeTargetType: true,
      includeType: { from: "target", objectType: AGENT_DEFINITION, addType: APPLICATION },
    },
  };
}

const homePanelAction = {
  objectType: PRODUCT_PANEL, kind: "action", effect: "write", batch: false, permission: [],
  inputSchema: cachedZodToRuntimeJsonSchema(z.object({}).strict()),
} as const;

const operations: DeclaredOperation[] = [
  {
    ...homePanelAction, id: SET_HOME_PANEL, target: { source: "input", input: "panel" },
    labelKey: "panels.productCatalog.panel.setAsHome", doneKey: "panels.productCatalog.panel.setAsHomeDone",
    targetLabelCall: "homePanel", call: { name: "setHomePanel", refusal: "homePanel" },
    resultSchema: cachedZodToRuntimeJsonSchema(z.object({ homePanelId: z.string().min(1) }).strict()),
    result: { objects: [{ from: "target" }], objectTypes: [PRODUCT_PANEL] },
  },
  {
    ...homePanelAction, id: RESET_HOME_PANEL, target: { source: "none" },
    labelKey: "panels.productCatalog.panel.resetHome", call: { name: "resetHomePanel", refusal: "homePanel" },
    resultSchema: cachedZodToRuntimeJsonSchema(z.object({ homePanelId: z.null() }).strict()),
    result: { fields: ["homePanelId"], objects: [{ from: "data.refreshId", objectType: PRODUCT_PANEL }], objectTypes: [PRODUCT_PANEL] },
  },
  {
    ...favoriteOperation(ADD_FAVORITE, "add", z.object({ title: z.string().min(1).max(200).optional() }).strict(),
      { name: "addFavorite", refusalCode: "FAVORITE_REFUSED" }, "favorited", true, "panels.favorite.added"),
    trimInput: ["title"],
  },
  favoriteOperation(REMOVE_FAVORITE, "remove", z.object({}).strict(), { name: "removeFavorite" },
    "favorited", false, "panels.favorite.removed"),
  favoriteOperation(MOVE_FAVORITE, "move", z.object({ direction: favoriteMoveDirectionSchema }).strict(),
    { name: "moveFavorite" }, "moved", true),
];

export const platformHomeOperationOwner: OperationOwner = {
  operations,
  text: platformHomeOperationText,
  calls: {
    writes: {
      ...favoriteOperationCalls.writes,
      async setHomePanel({ executor }, { primaryKey }: PanelRecordTarget) {
        await saveHomePanel(executor.owner, executor.credentials, primaryKey);
        return { homePanelId: primaryKey };
      },
      async resetHomePanel({ executor }) {
        await saveHomePanel(executor.owner, executor.credentials, null);
        return { homePanelId: null, refreshId: "default" };
      },
    },
    labels: {
      ...favoriteOperationCalls.labels,
      homePanel: ({ initiator }, { primaryKey }) => platformHomeTargetLabel(primaryKey, async () => {
        const panel = await readCurrentPanel(initiator.owner, initiator.credentials, primaryKey);
        return panel.name || panel.id;
      }),
    },
    refusals: { homePanel: (error, host) => catalogWriteRefusal(error, host.locale ?? host.executor.credentials.locale) },
  },
};
