import { Request, Response, Router } from "express";
import {
  platformSkillLanguage,
  platformSkillPackage,
  platformSkillVersions,
} from "../../services/skills/platform-packages";
import { asyncHandler } from "../utils/http";

// Built-in skill packages for external Agents keeping their installed copies in step with this instance.
// Any signed-in member may read them: they are the same public packages the product ships.
const router: ReturnType<typeof Router> = Router();

router.get(
  "/",
  asyncHandler(async (req: Request, res: Response) => {
    res.json({ success: true, skills: await platformSkillVersions(platformSkillLanguage(req.query.language)) });
  })
);

router.get(
  "/:id",
  asyncHandler(async (req: Request, res: Response) => {
    res.json({ success: true, ...await platformSkillPackage(platformSkillLanguage(req.query.language), req.params.id) });
  })
);

export default router;
