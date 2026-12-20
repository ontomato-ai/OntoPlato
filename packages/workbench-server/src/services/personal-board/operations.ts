import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  PERSONAL_BOARD, PIN_TO_PERSONAL_BOARD, CREATE_PERSONAL_BOARD, RENAME_PERSONAL_BOARD,
  ATTACH_PERSONAL_BOARD, DETACH_PERSONAL_BOARD, DELETE_PERSONAL_BOARD, SAVE_PERSONAL_BOARD_PANEL, PROMOTE_PERSONAL_BOARD_TO_APP,
} from "@ontomato/contracts/platform-object-types";
import {
  personalBoardPinInputSchema, personalBoardPinResultSchema, personalBoardChangeResultSchema,
  personalBoardCreateInputSchema, personalBoardRenameInputSchema, personalBoardAttachInputSchema,
  personalBoardDetachInputSchema, personalBoardDeleteInputSchema, personalBoardSavePanelInputSchema,
  personalBoardSavePanelResultSchema, personalBoardPromoteInputSchema, personalBoardPromoteResultSchema,
} from "@ontomato/contracts/platform-home";
import { requirePersonalBoardLogin } from "./identity";
import { tForLocale } from "../../i18n";
import { describeSchemaFields, runWithHttpRefusal } from "../product-panels/local-operations";
import type { PanelOperationActor, PanelOperationHost, PanelWriteServerOperation } from "../product-panels/server-operations";
import {
  attachPersonalBoard, createPersonalBoard, deletePersonalBoard, detachPersonalBoard, pinPersonalBoard, renamePersonalBoard, savePersonalBoard,
} from "./service";
import { promotePersonalBoard } from "./promotion";

function operation<Input extends Record<string, unknown>>(
  id: string, label: string, inputSchema: z.ZodType<Input, z.ZodTypeDef, unknown>, resultSchema: z.ZodTypeAny,
  run: (actor: PanelOperationActor, input: Input) => Promise<unknown>,
): PanelWriteServerOperation {
  const fieldKeys = ["name", "panelId", "expectedRevision", "sessionId", "runId", "artifactId", "artifactPath",
    "kind", "boardPanelId", "groupId", "boardName", "title", "content", "manifest", "theme", "template", "projections"];
  const fields = Object.fromEntries(fieldKeys.map(key => [key, { titleKey: `personalBoard.field.${key}` }]));
  return {
    handlerRef: id, binding: { kind: "PlatformOperation", id }, labelKey: `personalBoard.operation.${label}`,
    kind: "action", effect: "write", batch: false, targetSchema: z.null(),
    inputSchema: inputSchema as z.ZodType<Input>, resultSchema,
    describeLocalInputSchema(locale) {
      const description = describeSchemaFields(inputSchema, fields, locale);
      if (id !== PIN_TO_PERSONAL_BOARD) return description;
      const properties = runtimeJsonObjectSchema.parse(description.properties);
      const kind = runtimeJsonObjectSchema.parse(properties.kind);
      return { ...description, properties: { ...properties, kind: {
        ...kind, oneOf: ["chart", "dataset", "report"].map(value => ({ const: value, title: tForLocale(locale, `personalBoard.kind.${value}`) })),
      } } };
    },
    async prepareCall(host, call, { agentRun }) {
      requirePersonalBoardLogin(agentRun ? { ...host.executor.credentials, interactiveLogin: false } : host.executor.credentials);
      return call;
    },
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        requirePersonalBoardLogin(host.executor.credentials);
        const data = runtimeJsonObjectSchema.parse(resultSchema.parse(await run(host.executor, inputSchema.parse(input))));
        return { kind: "success", data, affected: { objectTypes: [PERSONAL_BOARD], objects: [] } };
      }, error => ({
        kind: "refusal", code: error.code ?? "PERSONAL_BOARD_REFUSED", message: error.message,
        ...(error.details !== undefined && { details: runtimeJsonObjectSchema.parse(error.details) }),
      }));
    },
  };
}

export const personalBoardOperations = [
  operation(PIN_TO_PERSONAL_BOARD, "pin", personalBoardPinInputSchema, personalBoardPinResultSchema, pinPersonalBoard),
  operation(CREATE_PERSONAL_BOARD, "create", personalBoardCreateInputSchema, personalBoardChangeResultSchema, createPersonalBoard),
  operation(RENAME_PERSONAL_BOARD, "rename", personalBoardRenameInputSchema, personalBoardChangeResultSchema, renamePersonalBoard),
  operation(ATTACH_PERSONAL_BOARD, "attach", personalBoardAttachInputSchema, personalBoardChangeResultSchema, attachPersonalBoard),
  operation(DETACH_PERSONAL_BOARD, "detach", personalBoardDetachInputSchema, personalBoardChangeResultSchema, detachPersonalBoard),
  operation(DELETE_PERSONAL_BOARD, "delete", personalBoardDeleteInputSchema, personalBoardChangeResultSchema, deletePersonalBoard),
  operation(SAVE_PERSONAL_BOARD_PANEL, "savePanel", personalBoardSavePanelInputSchema, personalBoardSavePanelResultSchema, savePersonalBoard),
  operation(PROMOTE_PERSONAL_BOARD_TO_APP, "promoteToApp", personalBoardPromoteInputSchema, personalBoardPromoteResultSchema, promotePersonalBoard),
];
