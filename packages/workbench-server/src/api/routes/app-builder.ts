import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { assertAppBuilderAccess } from "../../services/app-builder/access";
import { Router } from "express";
import { hostedAppIdSchema, workspaceImportSchema } from "@ontomato/contracts/workspaces";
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
  await assertAppBuilderAccess(credentials);
  const appId = hostedAppIdSchema.parse(req.params.appId);
  const { files } = sourcePublicationSchema.parse(req.body);
  res.json(await publishApplicationSourceFiles(owner, credentials, appId, files));
}));
appBuilderRouter.get("/apps-sdk/current", wrap(async (_req, res) => {
  res.json(await currentAppSdk());
}));
