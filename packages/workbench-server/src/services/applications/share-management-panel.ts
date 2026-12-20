import { z } from "zod";
import { applicationShareRevokeInputSchema } from "@ontomato/contracts/application-share-links";
import { APPLICATION_SHARE_LINK, REVOKE_APPLICATION_SHARE_LINK } from "@ontomato/contracts/platform-object-types";
import { BackendResponseError } from "../../utils/backend-client";
import { productGovernanceServiceHeaders } from "../product-governance/service-authentication";
import { requestOwnerPost } from "../product-panels/data-query-operations";
import { codeRefusal, runWithHttpRefusal } from "../product-panels/local-operations";
import { defaultReadRegistration } from "../product-panels/registered-data-read";
import type { PanelOperationHost, PanelWriteServerOperation } from "../product-panels/server-operations";

export const applicationShareLinkDataRead = defaultReadRegistration(APPLICATION_SHARE_LINK, "list");

export const revokeApplicationShareLinkOperation: PanelWriteServerOperation = {
  handlerRef: REVOKE_APPLICATION_SHARE_LINK,
  binding: { kind: "PlatformOperation", id: REVOKE_APPLICATION_SHARE_LINK },
  labelKey: "panels.applicationShareLink.revoke",
  kind: "action",
  effect: "write",
  batch: false,
  targetSchema: z.null(),
  inputSchema: applicationShareRevokeInputSchema,
  resultSchema: applicationShareRevokeInputSchema,
  execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
    const { id } = applicationShareRevokeInputSchema.parse(input);
    return runWithHttpRefusal(async () => {
      const response = await requestOwnerPost(host, "/internal/panel/application-share-links/revoke", { id }, {
        headers: productGovernanceServiceHeaders(),
      });
      if (!response.ok) throw new BackendResponseError(response.status, await response.text(), response.headers);
      return {
        kind: "success",
        data: { id },
        affected: { objects: [{ objectType: APPLICATION_SHARE_LINK, primaryKey: id }], objectTypes: [APPLICATION_SHARE_LINK] },
      };
    }, codeRefusal("SHARE_REVOKE_REFUSED"));
  },
};
