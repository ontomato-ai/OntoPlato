import { z } from "zod";
import { panelFormTargetSchema } from "@ontomato/contracts/panel-manifest";
import { operationAcceptsTargetType } from "@ontomato/contracts/panel-projection";
import { favoriteMoveDirectionSchema } from "@ontomato/contracts/platform-home";
import {
  ADD_FAVORITE, AGENT_DEFINITION, AGENT_SESSION, APPLICATION, FAVORITE,
  MOVE_FAVORITE, REMOVE_FAVORITE,
} from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import {
  codeRefusal,
  doneMessage,
  identitySchema,
  runWithHttpRefusal,
  targetIdentity,
} from "../product-panels/local-operations";
import type { PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation } from "../product-panels/server-operations";
import { addFavorite, favoriteLabel, moveFavorite, removeFavorite } from "./favorite-operation-calls";

const emptyInput = z.object({}).strict();
const targetTypes = {
  platformTypes: [APPLICATION, AGENT_DEFINITION, AGENT_SESSION],
  customerObjects: true,
};
const favoriteTargetSchema = panelFormTargetSchema.options[0].extend({ primaryKey: identitySchema }).refine(
  target => operationAcceptsTargetType(target.objectType, undefined, targetTypes),
  () => ({ message: tForLocale(undefined, "panels.favorite.invalidTarget") }),
);

const moveFavoriteInput = z.object({ direction: favoriteMoveDirectionSchema }).strict();

function favoriteAffected(target: PanelRecordTarget) {
  return {
    objects: [targetIdentity(target)],
    objectTypes: [
      FAVORITE,
      target.objectType,
      ...(target.objectType === AGENT_DEFINITION ? [APPLICATION] : []),
    ],
  };
}

function favoriteOperation<Input extends Record<string, unknown>>(config: {
  id: string;
  labelKey: string;
  doneKey?: string;
  inputSchema: z.ZodType<Input>;
  field: string;
  value: boolean;
  refusalCode?: string;
  run: (host: PanelOperationHost, target: PanelRecordTarget, input: Input) => Promise<void>;
}): PanelWriteServerOperation {
  const resultSchema = z.object({ [config.field]: z.literal(config.value) }).strict();
  return {
    handlerRef: config.id,
    binding: { kind: "PlatformOperation", id: config.id },
    labelKey: config.labelKey,
    kind: "action",
    effect: "write",
    batch: false,
    targetTypes,
    targetInput: "target",
    targetSchema: favoriteTargetSchema,
    targetLabel: favoriteLabel,
    ...(config.doneKey && { done: doneMessage(config.doneKey) }),
    inputSchema: config.inputSchema,
    resultSchema,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const parsed = config.inputSchema.parse(input);
        await config.run(host, recordTarget, parsed);
        return {
          kind: "success",
          data: { [config.field]: config.value },
          affected: favoriteAffected(recordTarget),
        };
      }, config.refusalCode ? codeRefusal(config.refusalCode) : undefined);
    },
  };
}

export const platformHomeOperations: readonly PanelWriteServerOperation[] = [
  favoriteOperation({
    id: ADD_FAVORITE,
    labelKey: "panels.favorite.add",
    doneKey: "panels.favorite.added",
    inputSchema: emptyInput,
    field: "favorited",
    value: true,
    refusalCode: "FAVORITE_REFUSED",
    run: (host, target) => addFavorite(host, target),
  }),
  favoriteOperation({
    id: REMOVE_FAVORITE,
    labelKey: "panels.favorite.remove",
    doneKey: "panels.favorite.removed",
    inputSchema: emptyInput,
    field: "favorited",
    value: false,
    run: (host, target) => removeFavorite(host, target),
  }),
  favoriteOperation({
    id: MOVE_FAVORITE,
    labelKey: "panels.favorite.move",
    inputSchema: moveFavoriteInput,
    field: "moved",
    value: true,
    run: (host, target, { direction }) => moveFavorite(host, target, direction),
  }),
];
