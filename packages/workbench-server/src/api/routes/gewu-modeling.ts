import { dispatchModeling } from "../../services/gewu/dispatch";
import { Router } from "express";
import { HttpError } from "../../utils/errors";
import { refuseAgentExecution } from "../../utils/request-identity";
import { admitEntryViaJava } from "../../services/product-panels/java-panel-reads";
import { modelingOperation } from "../../services/gewu/definition";
import { context, wrap } from "../utils/agent-host";

// The signed request itself is the capability; it never becomes a user session.
export function createGewuModelingRouter(exchange: typeof fetch = fetch, admit = admitEntryViaJava) {
  const router = Router();
  router.post("/", wrap(async (req, res) => {
    refuseAgentExecution(req);
    const { owner, credentials } = context(req);
    if (!credentials.interactiveLogin || credentials.executionKind === "preview" || !owner.userId)
      throw new HttpError(403, "Interactive application access required");
    const input = modelingOperation.parse(req.body);
    res.set("Cache-Control", "no-store").json(await dispatchModeling(input, owner, credentials, exchange, admit));
  }));
  return router;
}
