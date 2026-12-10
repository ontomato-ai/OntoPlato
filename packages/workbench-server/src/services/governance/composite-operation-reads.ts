import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import {
  INSPECT_MEMBER_ACCESS, INSPECT_POLICY_ACCESS, READ_MEMBER_ACCESS_CONTEXT,
} from "@ontomato/contracts/platform-object-types";
import type { SpecialRead } from "../product-panels/declared-operation-executor";
import type { PanelOperationHost } from "../product-panels/server-operations";
import { readMemberAccessContext } from "./panel-reads";
import { inspectPolicyAccessPayload } from "./policy-access";

function inspectAccess(host: PanelOperationHost, policyId: string | null, subjectId: string, input: RuntimeJsonObject) {
  return inspectPolicyAccessPayload(host.executor.credentials, host.executor.owner.domainId, policyId, {
    subjectId, entryId: input.entryId as string,
    actionTargets: input.actionTargets as Parameters<typeof inspectPolicyAccessPayload>[3]["actionTargets"],
  });
}

/** These computations combine Java authorization with Workbench-owned catalog or panel dependency facts. */
export const governanceCompositeReads = {
  [READ_MEMBER_ACCESS_CONTEXT]: (host, id, input) =>
    readMemberAccessContext(host.executor.owner, host.executor.credentials, id, input.inspectingPolicyId as string | undefined),
  [INSPECT_MEMBER_ACCESS]: (host, id, input) =>
    inspectAccess(host, null, id, input),
  [INSPECT_POLICY_ACCESS]: (host, id, input) =>
    inspectAccess(host, id, input.subjectId as string, input),
} satisfies Record<string, SpecialRead>;
