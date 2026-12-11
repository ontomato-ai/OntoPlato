import { Router } from "express";
import { SAVE_GENERAL_SETTINGS } from "@ontomato/contracts/platform-object-types";
import { executeDeclaredWrite } from "../../services/product-panels/declared-operation-executor";
import { operationHost } from "../../services/product-panels/operation-host";
import { panelServerOperation } from "../../services/product-panels/server-operations";
import { HttpError } from "../../utils/errors";
import { context, wrap } from "../utils/agent-host";

const handler = panelServerOperation(SAVE_GENERAL_SETTINGS);
const operation = handler.declared!;
const target = { kind: "object", objectType: operation.objectType, primaryKey: operation.fixedForm!.primaryKey } as const;

export const systemConfigRouter = Router();
systemConfigRouter.post("/system-config/general", wrap(async (req, res) => {
  const actor = context(req);
  const { outcome, ownerStatus } = await executeDeclaredWrite(operation, operationHost(actor), target,
    { values: req.body }, handler.resultSchema);
  if (outcome.kind !== "success" && ownerStatus === 400)
    throw new HttpError(400, "Invalid request", "INVALID_REQUEST", outcome.errors, { fieldErrors: outcome.errors });
  res.status(outcome.kind === "success" ? 200 : outcome.kind === "refusal" ? 422 : 500).json(outcome);
}));
