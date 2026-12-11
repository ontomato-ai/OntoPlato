import { Router } from "express";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import {
  getWorkbenchAppearance,
  saveWorkbenchAppearance,
  workbenchAppearanceSchema,
} from "../../config/workbench-appearance";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { sendError } from "../../utils/http-error-response";

const router: ReturnType<typeof Router> = Router();
const logger = createLogger("workbench-appearance");

router.use((req, res, next) => {
  if (!(req as AuthenticatedRequest).domainId) {
    sendError(res, new HttpError(403, "appearance.domainRequired", "DOMAIN_REQUIRED"), 403);
    return;
  }
  next();
});

router.get("/", async (req, res) => {
  try {
    res.json(await getWorkbenchAppearance((req as AuthenticatedRequest).domainId!));
  } catch (error) {
    logger.error("Failed to load workbench appearance", error);
    sendError(res, new HttpError(500, "appearance.loadFailed", "APPEARANCE_LOAD_FAILED"), 500);
  }
});

router.post("/", async (req, res) => {
  const parsed = workbenchAppearanceSchema.safeParse(req.body);
  if (!parsed.success) {
    sendError(res, new HttpError(400, "appearance.invalid", "INVALID_APPEARANCE"), 400);
    return;
  }
  try {
    await saveWorkbenchAppearance((req as AuthenticatedRequest).domainId!, parsed.data);
    res.json(parsed.data);
  } catch (error) {
    logger.error("Failed to save workbench appearance", error);
    sendError(res, new HttpError(500, "appearance.saveFailed", "APPEARANCE_SAVE_FAILED"), 500);
  }
});

export default router;
