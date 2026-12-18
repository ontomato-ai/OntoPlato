import { domainProductIdSchema } from "@ontomato/contracts/product-record-id";
import { readPersonalBoards, readPersonalBoardSource, reorderPersonalBoards } from "../../services/personal-board/service";
import { Router } from "express";
import { z } from "zod";
import {
  PERSONAL_BOARDS_PATH,
  personalBoardPreferencesSchema,
  homeFavoritesSchema,
} from "@ontomato/contracts/platform-home";
import { recentWorkInputSchema } from "@ontomato/contracts/personal-workspace";
import { personalWorkspaceStore } from "../../services/personal-workspace/store";
import {
  readHome,
  recordApplicationOpen,
  saveFavorites,
} from "../../services/platform-home/service";
import { context, wrap } from "../utils/agent-host";
import { HttpError } from "../../utils/errors";
import { sendError } from "../../utils/http-error-response";

const router: ReturnType<typeof Router> = Router();
const applicationId = z.string().min(1);

router.get(
  "/",
  wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    res.json(await readHome(owner, credentials));
  }),
);

router.put(
  "/favorites",
  wrap(async (req, res) => {
    const { items } = homeFavoritesSchema.parse(req.body);
    res.json(await saveFavorites(context(req).owner, items));
  }),
);

const boardsPath = PERSONAL_BOARDS_PATH.slice("/platform/home".length);

router.get(boardsPath, wrap(async (req, res) => {
  res.set("Cache-Control", "no-store").json(await readPersonalBoards(context(req)));
}));

router.put(boardsPath, wrap(async (req, res) => {
  res.set("Cache-Control", "no-store").json(await reorderPersonalBoards(context(req), personalBoardPreferencesSchema.parse(req.body)));
}));

router.get(`${boardsPath}/:panelId/source`, wrap(async (req, res) => {
  res.set("Cache-Control", "no-store").json(await readPersonalBoardSource(context(req), domainProductIdSchema.parse(req.params.panelId)));
}));

router.post(
  "/applications/:applicationId/open",
  wrap(async (req, res) => {
    res.json(
      await recordApplicationOpen(
        context(req).owner,
        applicationId.parse(req.params.applicationId),
      ),
    );
  }),
);

router.get(
  "/recent",
  wrap(async (req, res) => {
    res.json({ data: await personalWorkspaceStore.recent(context(req).owner) });
  }),
);

router.post(
  "/recent",
  wrap(async (req, res) => {
    const parsed = recentWorkInputSchema.safeParse(req.body);
    if (!parsed.success) {
      sendError(res, new HttpError(400, "INVALID_RECENT_WORK", "INVALID_RECENT_WORK"), 400);
      return;
    }
    const item = { ...parsed.data, visitedAt: new Date().toISOString() };
    await personalWorkspaceStore.recordVisit(context(req).owner, item);
    res.json({ data: item });
  }),
);

export default router;
