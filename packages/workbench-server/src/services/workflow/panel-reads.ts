import { WORKFLOW } from "@ontomato/contracts/platform-object-types";
import { operationTextFor } from "../product-panels/owner-operation";
import { ownerOperationCatalog } from "../product-panels/owner-operation-catalog";
import { defaultReadRegistration, type ContextualReadyPayloadOptions } from "../product-panels/registered-data-read";

const workflowText = operationTextFor(ownerOperationCatalog.locales);

const workflowReadyOptions: ContextualReadyPayloadOptions = ({ credentials }) => ({
  errorMessage: result => result.code === "WORKFLOW_NOT_FOUND"
    ? workflowText(credentials.locale, "panels.workflow.notFound") : undefined,
});

export const workflowDataReadRegistrations = [
  "count", "list", "query", "record", "graph", "form", "createForm",
  "grantCaseScopedSteps", "grantInForce", "grantSuperseded", "grantDirect",
].map(method => defaultReadRegistration(WORKFLOW, method, workflowReadyOptions));
