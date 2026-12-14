import { Router } from "express";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import {
  getWorkbenchAppearance,
  saveWorkbenchAppearance,
  workbenchAppearanceSchema,
} from "../../config/workbench-appearance";
import { tApp } from "../../i18n";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { normalizeErrorBody, zodIssuesToFieldErrors } from "../../utils/error-normalizer";
import { sendError, sendProblem } from "../../utils/http-error-response";

const router: ReturnType<typeof Router> = Router();
const logger = createLogger("workbench-appearance");

router.use((req, res, next) => {
  if (!(req as AuthenticatedRequest).domainId) {
    sendError(res, new HttpError(403, tApp("foundation.domain.required"), "DOMAIN_REQUIRED"), 403);
    return;
  }
  next();
});

router.get("/", async (req, res) => {
  try {
    res.json(await getWorkbenchAppearance((req as AuthenticatedRequest).domainId!));
  } catch (error) {
    logger.error("Failed to load workbench appearance", error instanceof Error ? error : new Error(String(error)));
    sendProblem(
      res,
      500,
      normalizeErrorBody(error, { status: 500, source: "workbench", treatAsTechnical: true }),
    );
  }
});

router.post("/", async (req, res) => {
  const parsed = workbenchAppearanceSchema.safeParse(req.body);
  if (!parsed.success) {
    sendError(
      res,
      new HttpError(400, tApp("foundation.validation.body"), "INVALID_APPEARANCE", undefined, {
        fieldErrors: zodIssuesToFieldErrors(parsed.error.issues),
      }),
      400,
    );
    return;
  }
  try {
    await saveWorkbenchAppearance((req as AuthenticatedRequest).domainId!, parsed.data);
    res.json(parsed.data);
  } catch (error) {
    logger.error("Failed to save workbench appearance", error instanceof Error ? error : new Error(String(error)));
    sendProblem(
      res,
      500,
      normalizeErrorBody(error, { status: 500, source: "workbench", treatAsTechnical: true }),
    );
  }
});

export default router;
