import { z } from "zod";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import {
  INSPECT_MEMBER_ACCESS, INSPECT_POLICY_ACCESS, LIST_PENDING_POLICY_GRANTS, PREVIEW_POLICY_ENTRY_GRANT,
  PREVIEW_POLICY_ENTRY_REVOKE, READ_MEMBER_ACCESS_CONTEXT,
} from "@ontomato/contracts/platform-object-types";
import { HttpError } from "../../utils/errors";
import { ownerEnvelopeSchema, ownerPost } from "../product-panels/data-query-operations";
import type { SpecialRead } from "../product-panels/declared-operation-executor";
import { ownerOperationCatalog } from "../product-panels/owner-operation-catalog";
import { operationTextFor } from "../product-panels/owner-operation";
import type { PanelOperationHost } from "../product-panels/server-operations";
import { readMemberAccessContext } from "./panel-reads";
import { inspectPolicyAccessPayload, listPendingPolicyGrantsPayload, policyEntryRevokePreviewPayload, previewEntryGrantPayload } from "./policy-access";

const operationText = operationTextFor(ownerOperationCatalog.locales);

const usageSchema = z.object({
  roleCount: z.number().int().nonnegative(), userCount: z.number().int().nonnegative(),
  roles: z.array(z.object({ id: z.string().min(1), name: z.string() })),
  kindLabels: z.record(z.string()), verbLabels: z.record(z.string()),
}).strict();

async function policyUsage(host: PanelOperationHost, id: string) {
  const receipt = await ownerPost(host, "/panel/governance/policies/usage", { id }, ownerEnvelopeSchema);
  if (!receipt.success) throw new HttpError(422, receipt.message ?? operationText(host.locale, "panels.governance.error.readPolicyImpact"),
    "PERMISSION_POLICY_USAGE_UNAVAILABLE");
  return usageSchema.parse(receipt.data);
}

function labelItems(items: RuntimeJsonValue, usage: z.infer<typeof usageSchema>) {
  return (items as RuntimeJsonObject[]).map(item => ({
    ...item, kindLabel: usage.kindLabels[String(item.kind)] ?? item.kind,
    verbLabel: usage.verbLabels[String(item.verb)] ?? item.verb,
  }));
}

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
  async [PREVIEW_POLICY_ENTRY_GRANT](host, id, input) {
    const [preview, usage] = await Promise.all([
      previewEntryGrantPayload(host.executor.credentials, host.executor.owner.domainId, id, input.entryIds as string[]), policyUsage(host, id),
    ]);
    return { ...preview, targetPolicyRoles: usage.roles, candidates: labelItems(preview.candidates, usage) };
  },
  async [PREVIEW_POLICY_ENTRY_REVOKE](host, id, input) {
    const [preview, { roleCount, userCount, roles }] = await Promise.all([
      policyEntryRevokePreviewPayload(host.executor.credentials, host.executor.owner.domainId, id, input.entryId as string), policyUsage(host, id),
    ]);
    return { ...preview, impact: { roleCount, userCount, roles } };
  },
  async [LIST_PENDING_POLICY_GRANTS](host, id) {
    const [pending, usage] = await Promise.all([
      listPendingPolicyGrantsPayload(host.executor.credentials, host.executor.owner.domainId, id), policyUsage(host, id),
    ]);
    return { ...pending, targetPolicyRoles: usage.roles, items: labelItems(pending.items, usage) };
  },
} satisfies Record<string, SpecialRead>;
