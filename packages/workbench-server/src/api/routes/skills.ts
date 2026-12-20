import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import path from "node:path";
import { NextFunction, Request, Response, Router } from "express";
import multer from "multer";
import { hasMarketManifest } from "../../services/market/manifest";
import { marketInstaller } from "../../services/market/use-cases";
import { importMarketSkillArchive } from "../../services/skills/market-owner";
import { skillManager } from "../../services/skills/skill-manager";
import { filterReadableAgentDefinitions } from "../../services/assistant/definitions";
import { formatInvalidSkillPackageMessage } from "../../core/skills/error-message";
import { InvalidSkillPackageError } from "../../core/skills/manifest";
import { t, tApp } from "../../i18n";
import { credentialsFromRequest, type AuthenticatedRequest } from "../../utils/request-identity";
import { asyncHandler, buildAttachmentContentDisposition, sendError } from "../utils/http";
import { HttpError } from "../../utils/errors";
const router: ReturnType<typeof Router> = Router();
const upload = multer({ storage: multer.memoryStorage() });

function requireDomain(req: Request, res: Response, next: NextFunction): void {
  if (!(req as AuthenticatedRequest).domainId) {
    sendError(res, new HttpError(403, tApp("foundation.domain.required")));
    return;
  }
  next();
}

function referenceAccess(request: AuthenticatedRequest, domainId: string) {
  const owner = { domainId, userId: request.userId };
  const credentials = credentialsFromRequest(request);
  return {
    credentials,
    readableAgentIds: (ids: readonly string[]) => filterReadableAgentDefinitions(owner, credentials, ids),
  };
}

// Read-only endpoints — authenticated by the shared /api boundary.
router.get(
  workbenchRoutePath(workbenchManagement.skillLibraryRead.routes.list, "/api/skills"),
  asyncHandler(async (req: Request, res: Response) => {
    const domainId = (req as AuthenticatedRequest).domainId;
    const catalogue = domainId ? await skillManager.getAllSkills(domainId, credentialsFromRequest(req as AuthenticatedRequest)) : { skills: [] };
    res.json({ success: true, ...catalogue });
  })
);

router.get(
  workbenchRoutePath(workbenchManagement.skillLibraryRead.routes.search, "/api/skills"),
  asyncHandler(async (req: Request, res: Response) => {
    const domainId = (req as AuthenticatedRequest).domainId;
    const query = String(req.query.q || "").trim();
    const catalogue = domainId ? await skillManager.searchSkills(domainId, query, credentialsFromRequest(req as AuthenticatedRequest)) : { skills: [] };
    res.json({ success: true, ...catalogue });
  })
);

router.get(
  workbenchRoutePath(workbenchManagement.skillLibraryRead.routes.references, "/api/skills"),
  asyncHandler(async (req: Request, res: Response) => {
    const request = req as AuthenticatedRequest;
    const { domainId } = request;
    const affectedAgents = domainId
      ? await skillManager.getSkillReferences(domainId, req.params.id, referenceAccess(request, domainId))
      : [];
    res.json({ success: true, affectedAgents });
  })
);

router.get(
  workbenchRoutePath(workbenchManagement.skillLibraryRead.routes.files, "/api/skills"),
  asyncHandler(async (req: Request, res: Response) => {
    const domainId = (req as AuthenticatedRequest).domainId;
    const files = domainId ? await skillManager.listSkillFiles(domainId, req.params.id, credentialsFromRequest(req as AuthenticatedRequest)) : [];
    res.json({ success: true, files });
  })
);

router.get(
  workbenchRoutePath(workbenchManagement.skillLibraryRead.routes.file, "/api/skills"),
  requireDomain,
  asyncHandler(async (req: Request, res: Response) => {
    const requestedPath = String(req.query.path ?? "");
    const domainId = (req as AuthenticatedRequest).domainId!;
    const credentials = credentialsFromRequest(req as AuthenticatedRequest);
    if (req.query.download === "true" || req.query.download === "1") {
      const bytes = await skillManager.readSkillFileBytes(domainId, req.params.id, requestedPath, credentials);
      const basename = path.posix.basename(requestedPath) || "download.bin";
      res.setHeader("Content-Type", "application/octet-stream");
      res.setHeader("Content-Disposition", buildAttachmentContentDisposition(basename));
      res.setHeader("Cache-Control", "no-store");
      res.send(bytes);
      return;
    }
    const preview = await skillManager.previewSkillFile(domainId, req.params.id, requestedPath, credentials);
    res.json({ success: true, content: preview.content, binary: preview.binary, size: preview.size });
  })
);

router.get(
  workbenchRoutePath(workbenchManagement.skillLibraryRead.routes.export, "/api/skills"),
  asyncHandler(async (req: Request, res: Response) => {
    const domainId = (req as AuthenticatedRequest).domainId;
    if (!domainId) {
      res.status(204).end();
      return;
    }
    const zipBuffer = await skillManager.exportSkill(domainId, req.params.id, credentialsFromRequest(req as AuthenticatedRequest));
    res.setHeader("Content-Type", "application/zip");
    res.setHeader("Content-Disposition", `attachment; filename="${req.params.id}.zip"`);
    res.send(zipBuffer);
  })
);

// Write endpoints — authenticated by the shared /api boundary and require a domain.
router.delete(
  workbenchRoutePath(workbenchManagement.skillLibraryChange.routes.delete, "/api/skills"),
  requireDomain,
  asyncHandler(async (req: Request, res: Response) => {
    const request = req as AuthenticatedRequest;
    const domainId = request.domainId!;
    const result = await skillManager.deleteSkill(
      domainId,
      req.params.id,
      referenceAccess(request, domainId),
    );
    res.json({ success: true, ...result });
  })
);

router.post(
  workbenchRoutePath(workbenchManagement.skillLibraryChange.routes.import, "/api/skills"),
  requireDomain,
  upload.single("file"),
  asyncHandler(async (req: Request, res: Response) => {
    try {
      if (!req.file) {
        throw new HttpError(400, t("api.noFileUploaded"));
      }
      if (!req.file.originalname.endsWith(".zip")) {
        throw new HttpError(400, t("api.onlyZipSupported"));
      }
      const overwrite =
        req.query.overwrite === "true" || (req.body && (req.body as any).overwrite === "true");
      const request = req as AuthenticatedRequest;
      const credentials = credentialsFromRequest(request);
      if (hasMarketManifest(req.file.buffer)) {
        const imported = await importMarketSkillArchive(
          marketInstaller, request.domainId!, request.userId, req.file.buffer, credentials, overwrite,
        );
        res.json({
          success: true,
          skill: imported.skill,
          installation: imported.installation,
          ...(imported.guidance && { guidance: imported.guidance }),
        });
        return;
      }
      const skill = await skillManager.importSkill(
        request.domainId!,
        req.file.buffer,
        credentials,
        overwrite,
        request.userId,
      );
      res.json({ success: true, skill });
    } catch (error: unknown) {
      if (error instanceof InvalidSkillPackageError) {
        const locale = (req as AuthenticatedRequest).locale;
        throw new HttpError(
          error.status,
          formatInvalidSkillPackageMessage(error, locale),
          error.code,
          error.reason?.detail ? { detail: error.reason.detail } : undefined,
          error.reason?.params ? { params: error.reason.params } : undefined,
        );
      }
      throw error;
    }
  })
);

export default router;
