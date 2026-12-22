import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { assertAppBuilderAccess } from "../../services/app-builder/access";
import { Router } from "express";
import { hostedAppIdSchema, workspaceImportSchema } from "@ontomato/contracts/workspaces";
import { HttpError } from "../../utils/errors";
import { context, wrap } from "../utils/agent-host";
import { currentAppSdk } from "../../services/app-builder/sdk";
import { publishApplicationSourceFiles } from "../../services/app-builder/project-service";

const sourcePublicationSchema = workspaceImportSchema.pick({ files: true }).strict();

export const appBuilderRouter = Router();
appBuilderRouter.get("/app-builder/type-table", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  await assertAppBuilderAccess(credentials);
  const { readPanelTypeTable } = await import("../../services/product-panels/type-table");
  res.json(await readPanelTypeTable(owner, credentials));
}));
/** `panel register <application dir>`: the CLI hands its source tree to the application's builder project to publish. */
appBuilderRouter.post(workbenchRoutePath(workbenchManagement.applicationSave.routes.publish, "/api"), wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  if (credentials.executionKind === "preview") {
    throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
  }
  if (req.header(AGENT_EXECUTION_HEADER) !== undefined) {
    throw new HttpError(403, "Application publication requires user confirmation in Application Builder", "FORBIDDEN");
  }
  await assertAppBuilderAccess(credentials);
  const appId = hostedAppIdSchema.parse(req.params.appId);
  const { files } = sourcePublicationSchema.parse(req.body);
  res.json(await publishApplicationSourceFiles(owner, credentials, appId, files));
}));
appBuilderRouter.get("/apps-sdk/current", wrap(async (_req, res) => {
  res.json(await currentAppSdk());
}));
