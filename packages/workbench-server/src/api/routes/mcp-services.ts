import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { requireManagement } from "../../identity/management";
import { Router, type Request, type Response } from "express";
import { validateBody } from "../middleware/validate";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import { mcpServiceWriteSchema } from "@ontomato/contracts/agent-runtime-mcp";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";
import { sendError } from "../../utils/http-error-response";

const router: ReturnType<typeof Router> = Router();
const domain = (req: Request) => (req as AuthenticatedRequest).domainId!;
const client = (req: Request) => new RuntimeClient(domain(req));

function fail(res: Response, error: unknown): void {
  if (error instanceof HttpError) {
    sendError(res, error);
    return;
  }
  sendError(res, new HttpError(500, "Unable to access MCP configuration", "MCP_CONFIG_FAILED"), 500);
}

router.use((req, res, next) => {
  if (!domain(req)) {
    sendError(res, new HttpError(403, "Domain required", "DOMAIN_REQUIRED"), 403);
    return;
  }
  next();
});

// Agent selection only needs names; connection credentials remain in the management boundary.
router.get("/names", async (req, res) => {
  try {
    res.json(await client(req).mcpOptions());
  } catch (error) {
    fail(res, error);
  }
});

function mcpAdmission(operation: { id: string }) {
  return requireManagement(operation, (res, error) => {
    const status = error instanceof HttpError ? error.status : 502;
    const code = status === 403 ? "FORBIDDEN" : status === 401 ? "UNAUTHORIZED" : "DEPENDENCY_UNAVAILABLE";
    const message = status === 403 ? "MCP management permission required"
      : status === 401 ? "MCP management credentials rejected"
      : "Unable to verify MCP management permission";
    sendError(res, new HttpError(status, message, code), status);
  });
}

router.get(workbenchRoutePath(workbenchManagement.mcpServicesRead.routes.list, "/api/mcp/services"), mcpAdmission(workbenchManagement.mcpServicesRead), async (req, res) => {
  try {
    res.json(await client(req).mcpServices());
  } catch (error) {
    fail(res, error);
  }
});

router.post(workbenchRoutePath(workbenchManagement.mcpServicesCreate.routes.write, "/api/mcp/services"), mcpAdmission(workbenchManagement.mcpServicesCreate), validateBody(mcpServiceWriteSchema), async (req, res) => {
  try {
    await client(req).saveMcpService(req.body);
    res.status(201).json({ success: true });
  } catch (error) {
    fail(res, error);
  }
});

router.put(workbenchRoutePath(workbenchManagement.mcpServicesChange.routes.write, "/api/mcp/services"), mcpAdmission(workbenchManagement.mcpServicesChange), validateBody(mcpServiceWriteSchema), async (req, res) => {
  try {
    await client(req).saveMcpService(req.body, req.params.id);
    res.json({ success: true });
  } catch (error) {
    fail(res, error);
  }
});

router.delete(workbenchRoutePath(workbenchManagement.mcpServicesDelete.routes.write, "/api/mcp/services"), mcpAdmission(workbenchManagement.mcpServicesDelete), async (req, res) => {
  try {
    await client(req).deleteMcpService(req.params.id);
    res.json({ success: true });
  } catch (error) {
    fail(res, error);
  }
});

router.get(workbenchRoutePath(workbenchManagement.mcpServicesRead.routes.tools, "/api/mcp/services"), mcpAdmission(workbenchManagement.mcpServicesRead), async (req, res) => {
  const controller = new AbortController();
  res.on("close", () => controller.abort());
  try {
    const result = await client(req).mcpTools(req.params.id, controller.signal);
    if (!controller.signal.aborted) res.json(result);
  } catch (error) {
    if (!controller.signal.aborted) fail(res, error);
  }
});

export default router;
