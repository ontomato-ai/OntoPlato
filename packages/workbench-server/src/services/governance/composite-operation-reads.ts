import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import {
  INSPECT_MEMBER_ACCESS, INSPECT_POLICY_ACCESS, PERMISSION_POLICY, READ_MEMBER_ACCESS_CONTEXT, USER,
} from "@ontomato/contracts/platform-object-types";
import { selectedTargetSchema } from "../product-panels/local-operations";
import type { PanelOperationHost, PanelReadServerOperation, PanelRecordTarget } from "../product-panels/server-operations";
import { readMemberAccessContext } from "./panel-reads";
import { inspectPolicyAccessPayload } from "./policy-access";

const nonEmptyId = z.string().min(1);
const actionTargetSchema = z.object({
  actionId: nonEmptyId,
  className: nonEmptyId,
  objectId: nonEmptyId,
  fields: runtimeJsonObjectSchema.optional(),
}).strict();

const accessContextInputSchema = z.object({
  inspectingPolicyId: nonEmptyId.optional(),
}).strict();

const inspectMemberAccessInputSchema = z.object({
  entryId: nonEmptyId,
  actionTargets: z.array(actionTargetSchema).optional(),
}).strict();

const inspectPolicyAccessInputSchema = z.object({
  subjectId: nonEmptyId,
  entryId: nonEmptyId,
  actionTargets: z.array(actionTargetSchema).optional(),
}).strict();

function inspectAccess(host: PanelOperationHost, policyId: string | null, subjectId: string, input: RuntimeJsonObject) {
  return inspectPolicyAccessPayload(host.executor.credentials, host.executor.owner.domainId, policyId, {
    subjectId, entryId: input.entryId as string,
    actionTargets: input.actionTargets as Parameters<typeof inspectPolicyAccessPayload>[3]["actionTargets"],
  });
}

/** These computations combine Java authorization with Workbench-owned catalog or panel dependency facts. */
export const governanceCompositeReadOperations: readonly PanelReadServerOperation[] = [
  {
    handlerRef: READ_MEMBER_ACCESS_CONTEXT,
    binding: { kind: "PlatformOperation", id: READ_MEMBER_ACCESS_CONTEXT },
    labelKey: "panels.governance.user.operations.accessContext",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "member" },
    targetType: USER,
    targetSchema: selectedTargetSchema(USER),
    managementPermissions: ["authorization.policies.read", "members.read", "roles.read"],
    inputSchema: accessContextInputSchema,
    resultSchema: panelReadOperationJsonResultSchema,
    async execute(host, call) {
      const input = accessContextInputSchema.parse(call.input);
      const value = await readMemberAccessContext(
        host.executor.owner,
        host.executor.credentials,
        (call.target as PanelRecordTarget).primaryKey,
        input.inspectingPolicyId,
      );
      return { kind: "json", value };
    },
  },
  {
    handlerRef: INSPECT_MEMBER_ACCESS,
    binding: { kind: "PlatformOperation", id: INSPECT_MEMBER_ACCESS },
    labelKey: "panels.governance.user.operations.inspectAccess",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "member" },
    targetType: USER,
    targetSchema: selectedTargetSchema(USER),
    managementPermissions: ["authorization.policies.read"],
    inputSchema: inspectMemberAccessInputSchema,
    resultSchema: panelReadOperationJsonResultSchema,
    async execute(host, call) {
      const input = inspectMemberAccessInputSchema.parse(call.input);
      const value = await inspectAccess(host, null, (call.target as PanelRecordTarget).primaryKey, input);
      return { kind: "json", value };
    },
  },
  {
    handlerRef: INSPECT_POLICY_ACCESS,
    binding: { kind: "PlatformOperation", id: INSPECT_POLICY_ACCESS },
    labelKey: "panels.governance.policy.operations.inspectAccess",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: "policy" },
    targetType: PERMISSION_POLICY,
    targetSchema: selectedTargetSchema(PERMISSION_POLICY),
    managementPermissions: ["authorization.policies.read"],
    inputSchema: inspectPolicyAccessInputSchema,
    resultSchema: panelReadOperationJsonResultSchema,
    async execute(host, call) {
      const input = inspectPolicyAccessInputSchema.parse(call.input);
      const value = await inspectAccess(host, (call.target as PanelRecordTarget).primaryKey, input.subjectId, input);
      return { kind: "json", value };
    },
  },
];
