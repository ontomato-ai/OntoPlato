import { z } from "zod";
import { favoriteMoveDirectionSchema } from "@ontomato/contracts/platform-home";
import {
  ADD_FAVORITE, AGENT_DEFINITION, AGENT_SESSION, APPLICATION, DASHBOARD, DASHBOARD_CARD, FAVORITE, MOVE_FAVORITE, REMOVE_FAVORITE,
} from "@ontomato/contracts/platform-object-types";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { favoriteOperationCalls } from "./favorite-operation-calls";
import { favoriteOperationText } from "./favorite-operation-locales";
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

const operations: DeclaredOperation[] = [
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

export const favoriteOperationOwner: OperationOwner = { operations, text: favoriteOperationText, calls: favoriteOperationCalls };
