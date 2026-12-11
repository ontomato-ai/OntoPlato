import { Router } from "express";
import { recentWorkInputSchema } from "@ontomato/contracts/personal-workspace";
import { personalWorkspaceStore, type PersonalWorkspaceOwner } from "../../services/personal-workspace/store";
import { requireDomainId, type AuthenticatedRequest } from "../../utils/request-identity";
import { asyncHandler, sendError } from "../utils/http";
import { HttpError } from "../../utils/errors";

const router: ReturnType<typeof Router> = Router();
function owner(req: AuthenticatedRequest): PersonalWorkspaceOwner {
  return { domainId: requireDomainId(req), userId: req.userId };
}
router.get("/recent", asyncHandler(async (req, res) => {
  res.json({ data: await personalWorkspaceStore.recent(owner(req as AuthenticatedRequest)) });
}));
router.post("/recent", asyncHandler(async (req, res) => {
  const parsed = recentWorkInputSchema.safeParse(req.body);
  if (!parsed.success) {
    sendError(res, new HttpError(400, "INVALID_RECENT_WORK", "INVALID_RECENT_WORK"), 400);
    return;
  }
  const item = { ...parsed.data, visitedAt: new Date().toISOString() };
  await personalWorkspaceStore.recordVisit(owner(req as AuthenticatedRequest), item);
  res.json({ data: item });
}));
export default router;
