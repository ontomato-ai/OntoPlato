import { z } from "zod";
import { panelFormTargetSchema } from "@ontomato/contracts/panel-manifest";
import { operationAcceptsTargetType } from "@ontomato/contracts/panel-projection";
import { favoriteMoveDirectionSchema } from "@ontomato/contracts/platform-home";
import {
  ADD_FAVORITE, AGENT_DEFINITION, AGENT_SESSION, APPLICATION, DASHBOARD, DASHBOARD_CARD, FAVORITE,
  MOVE_FAVORITE, PRODUCT_PANEL, REMOVE_FAVORITE, RESET_HOME_PANEL, SET_HOME_PANEL,
} from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import { catalogWriteRefusal } from "../product-panels/catalog-write-refusal";
import { readCurrentPanel } from "../product-panels/current";
import {
  codeRefusal,
  doneMessage,
  identitySchema,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
} from "../product-panels/local-operations";
import type { PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation } from "../product-panels/server-operations";
import { addFavorite, favoriteLabel, moveFavorite, removeFavorite } from "./favorite-operation-calls";
import { platformHomeTargetLabel, saveHomePanel } from "./service";

const emptyInput = z.object({}).strict();
const homePanelTarget = selectedTargetSchema(PRODUCT_PANEL);
const targetTypes = {
  platformTypes: [APPLICATION, AGENT_DEFINITION, DASHBOARD, DASHBOARD_CARD, AGENT_SESSION],
  customerObjects: true,
};
const favoriteTargetSchema = panelFormTargetSchema.options[0].extend({ primaryKey: identitySchema }).refine(
  target => operationAcceptsTargetType(target.objectType, undefined, targetTypes),
  () => ({ message: tForLocale(undefined, "panels.favorite.invalidTarget") }),
);

const addFavoriteInput = z.object({ title: z.string().trim().min(1).max(200).optional() }).strict();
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

function homePanelRefusal(host: PanelOperationHost) {
  return (error: Parameters<typeof catalogWriteRefusal>[0]) =>
    catalogWriteRefusal(error, host.locale ?? host.executor.credentials.locale);
}

export const platformHomeOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: SET_HOME_PANEL,
    binding: { kind: "PlatformOperation", id: SET_HOME_PANEL },
    labelKey: "panels.productCatalog.panel.setAsHome",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PRODUCT_PANEL,
    targetInput: "panel",
    targetSchema: homePanelTarget,
    targetLabel: ({ initiator }, { primaryKey }) => platformHomeTargetLabel(primaryKey, async () => {
      const panel = await readCurrentPanel(initiator.owner, initiator.credentials, primaryKey);
      return panel.name || panel.id;
    }),
    done: doneMessage("panels.productCatalog.panel.setAsHomeDone"),
    inputSchema: emptyInput,
    resultSchema: z.object({ homePanelId: z.string().min(1) }).strict(),
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await saveHomePanel(host.executor.owner, host.executor.credentials, recordTarget.primaryKey);
        return {
          kind: "success",
          data: { homePanelId: recordTarget.primaryKey },
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [PRODUCT_PANEL] },
        };
      }, homePanelRefusal(host));
    },
  },
  {
    handlerRef: RESET_HOME_PANEL,
    binding: { kind: "PlatformOperation", id: RESET_HOME_PANEL },
    labelKey: "panels.productCatalog.panel.resetHome",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PRODUCT_PANEL,
    targetSchema: z.null(),
    inputSchema: emptyInput,
    resultSchema: z.object({ homePanelId: z.null() }).strict(),
    execute(host: PanelOperationHost) {
      return runWithHttpRefusal(async () => {
        await saveHomePanel(host.executor.owner, host.executor.credentials, null);
        return {
          kind: "success",
          data: { homePanelId: null },
          affected: { objects: [{ objectType: PRODUCT_PANEL, primaryKey: "default" }], objectTypes: [PRODUCT_PANEL] },
        };
      }, homePanelRefusal(host));
    },
  },
  favoriteOperation({
    id: ADD_FAVORITE,
    labelKey: "panels.favorite.add",
    doneKey: "panels.favorite.added",
    inputSchema: addFavoriteInput,
    field: "favorited",
    value: true,
    refusalCode: "FAVORITE_REFUSED",
    run: (host, target, { title }) => addFavorite(host, target, title),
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
