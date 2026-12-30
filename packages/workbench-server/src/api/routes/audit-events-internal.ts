import { Router } from "express";
import { auditEventInputSchema } from "@ontomato/contracts/audit-trail";
import { platformService } from "../middleware/platform-service";
import { recordAuditEvent } from "../../services/audit/events";
import { asyncHandler } from "../utils/http";

/**
 * Internal ingest boundary for services that own an authentication or operation surface outside Workbench
 * (currently the data engine's login endpoints). It accepts the same validated event shape as local emitters.
 */
const router: ReturnType<typeof Router> = Router();

router.post(
  "/events",
  platformService,
  asyncHandler(async (req, res) => {
    const event = auditEventInputSchema.parse(req.body);
    await recordAuditEvent({ ...event, source: event.source || "data-engine" });
    res.status(204).end();
  }),
);

export default router;
