import { Router } from "express";
import { agentSessionStateSchema } from "@ontomato/contracts/agent-session-state";
import { id, wrap } from "../utils/agent-host";
import { admitApplicationReader } from "../utils/application-reader";
import { agentSessionStateStore, type SessionStateScope } from "../../services/agent-session-state/store";

/** A page's state for one of the reader's conversations, keyed by the page's own application. */
const agentSessionStateRouter = Router();

agentSessionStateRouter.use((_req, res, next) => {
  res.set("Cache-Control", "private, no-store");
  next();
});

async function scope(req: Parameters<typeof admitApplicationReader>[0]): Promise<SessionStateScope> {
  const { appId, userId, domainId } = await admitApplicationReader(req, "FORBIDDEN");
  return { appId, userId, domainId, sessionId: id(req, "sessionId") };
}

agentSessionStateRouter.get("/:appId/:sessionId", wrap(async (req, res) => {
  res.json(await agentSessionStateStore.read(await scope(req)));
}));
agentSessionStateRouter.put("/:appId/:sessionId", wrap(async (req, res) => {
  const target = await scope(req);
  const { value, revision } = agentSessionStateSchema.parse(req.body);
  res.json(await agentSessionStateStore.write(target, value, revision));
}));

export { agentSessionStateRouter };
