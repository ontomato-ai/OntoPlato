import { z } from "zod";
import { initialEntryOpeningResultSchema } from "@ontomato/contracts/entry-dependencies";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import {
  APPLICATION, APPLICATION_CREATE_DRAFT, APPLICATION_DELETE_DRAFT, APPLICATION_ROLLBACK_BUILDER_RELEASE,
} from "@ontomato/contracts/platform-object-types";
import { workspaceIdSchema, workspaceRestoreSchema } from "@ontomato/contracts/workspaces";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type { DeclaredOperation, OperationOwner } from "../product-panels/owner-operation";
import { builderOperationCalls, releaseInput } from "./project-operation-calls";
import { builderOperationText } from "./project-operation-locales";

const empty = z.object({}).strict();
const publicationResult = z.object({
  appId: z.string(),
  releaseId: workspaceIdSchema,
  commit: workspaceRestoreSchema.shape.commit,
  openingAccess: initialEntryOpeningResultSchema.optional(),
}).strict();

const schema = (value: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(value, { effectStrategy: "input" });
const base = { objectType: APPLICATION, effect: "write", batch: false, permission: [] } as const;
const action = {
  ...base, kind: "action", target: { source: "input", input: "app" }, targetLabelCall: "application",
} as const;
const affectedApplication = { from: "target" };

const operations = [
  {
    ...base, kind: "form.save", target: { source: "draft" }, formTarget: "draft", create: true, formBinding: "operation",
    id: APPLICATION_CREATE_DRAFT, labelKey: "panels.appBuilder.createDraft",
    inputSchema: schema(panelFormSaveInputSchema),
    resultSchema: schema(z.object({ id: z.string().min(1).max(128) }).strict()),
    call: { name: "createDraft", refusal: "draft" },
    result: { objects: [{ from: "data.id", objectType: APPLICATION }], objectTypes: [APPLICATION] },
  },
  {
    ...action, id: APPLICATION_DELETE_DRAFT, labelKey: "panels.appBuilder.deleteDraft",
    inputSchema: schema(empty), resultSchema: schema(empty),
    availability: { kind: "owner", plan: "deleteDraft" }, impact: { call: "deleteDraft" },
    call: { name: "deleteDraft", refusalCode: "INVALID_REQUEST" },
    result: { value: {}, objects: [], objectTypes: [APPLICATION], removed: [affectedApplication] },
  },
  {
    ...action, id: APPLICATION_ROLLBACK_BUILDER_RELEASE, labelKey: "panels.appBuilder.rollbackRelease",
    inputSchema: schema(releaseInput), resultSchema: schema(publicationResult),
    availability: { kind: "owner", plan: "rollback" }, impact: { call: "rollback" },
    call: { name: "rollback", refusalCode: "INVALID_REQUEST" },
    result: { objects: [affectedApplication], objectTypes: [APPLICATION] },
  },
] satisfies DeclaredOperation[];

export const builderProjectOperationOwner: OperationOwner = {
  operations, text: builderOperationText, calls: builderOperationCalls,
  inputSchemas: { [APPLICATION_CREATE_DRAFT]: panelFormSaveInputSchema },
};
