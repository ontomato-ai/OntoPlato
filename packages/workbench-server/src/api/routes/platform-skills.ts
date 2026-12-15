import { Request, Response, Router } from "express";
import {
  platformSkillBundle,
  platformSkillLanguage,
  platformSkillPackage,
  platformSkillVersions,
} from "../../services/skills/platform-packages";
import { asyncHandler, buildAttachmentContentDisposition } from "../utils/http";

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
  "/bundle",
  asyncHandler(async (req: Request, res: Response) => {
    const { filename, bytes } = await platformSkillBundle(platformSkillLanguage(req.query.language), {
      location: { protocol: req.protocol, headers: req.headers },
    });
    res.set({
      "Content-Type": "application/zip",
      "Content-Disposition": buildAttachmentContentDisposition(filename),
      "Cache-Control": "no-store",
    }).send(bytes);
  })
);

router.get(
  "/:id",
  asyncHandler(async (req: Request, res: Response) => {
    res.json({ success: true, ...await platformSkillPackage(platformSkillLanguage(req.query.language), req.params.id) });
  })
);

export default router;
