import { Request, Response, Router } from "express";
import { publishedMcpCatalogue } from "../../services/mcp/catalog";
import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { requireManagement } from "../../identity/management";
import { asyncHandler } from "../utils/http";
import mcpServicesRouter from "./mcp-services";

const router: ReturnType<typeof Router> = Router();
router.use("/services", mcpServicesRouter);

router.get(
  workbenchRoutePath(workbenchManagement.publishedMcpRead.routes.tools, "/api/mcp"),
  requireManagement(workbenchManagement.publishedMcpRead),
  asyncHandler(async (req: Request, res: Response) => {
    res.json(await publishedMcpCatalogue(req));
  })
);

export default router;
