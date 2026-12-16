import { Router } from "express";
import { hostedAppIdSchema } from "@ontomato/contracts/workspaces";
import { MARKET_ROUTES, marketApplicationExportRequestSchema } from "@ontomato/contracts/market";
import { refuseAgentExecution } from "../../utils/request-identity";
import { applicationMarketCall } from "../../services/app-builder/market-owner";
import { exportMarketApplication } from "../../services/app-builder/market-export";
import { context, wrap } from "../utils/agent-host";
import { buildAttachmentContentDisposition } from "../utils/http";
import { rejectMarketPreview } from "./market";

export const marketApplicationsRouter = Router();

marketApplicationsRouter.post(MARKET_ROUTES.exportApplication, rejectMarketPreview, wrap(async (req, res) => {
  refuseAgentExecution(req);
  const { owner, credentials } = context(req);
  const appId = hostedAppIdSchema.parse(req.params.appId);
  const request = marketApplicationExportRequestSchema.parse(req.body);
  const bytes = await exportMarketApplication(owner, credentials, appId, request);
  res.type("application/zip")
    .set("Content-Disposition", buildAttachmentContentDisposition(`${appId}-${request.version}.zip`))
    .send(bytes);
}));

marketApplicationsRouter.post(MARKET_ROUTES.transferApplication, rejectMarketPreview, wrap(async (req, res) => {
  refuseAgentExecution(req);
  const { credentials } = context(req);
  const appId = hostedAppIdSchema.parse(req.params.appId);
  await applicationMarketCall("local-maintenance", appId, credentials, {});
  res.status(204).end();
}));
