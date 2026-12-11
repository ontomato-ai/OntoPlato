import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { Router } from "express";
import { z } from "zod";
import { applicationCatalogueCreateSchema } from "@ontomato/contracts/application-catalogue";
import {
  applicationPanelReferencesRequestSchema,
  registerApplicationPanelUsesRequestSchema,
} from "@ontomato/contracts/product-panels";
import { HttpError } from "../../utils/errors";
import { getLocaleFromRequest } from "../../utils/request";
import { readInitialEntryCandidates } from "../../services/governance/policy-access";
import { applicationCatalogueClient } from "../../services/product-panels/application-catalogue";
import { validateApplicationPanelReferences } from "../../services/product-panels/current";
import { context, wrap } from "../utils/agent-host";
import { parseRegistration } from "../utils/registration";

const paramsSchema = z.object({ id: z.string().min(1) });
const createQuerySchema = z.enum(["true", "false"]).default("false");

export const applicationsRouter = Router();

applicationsRouter.put(workbenchRoutePath(workbenchManagement.applicationSave.routes.register, "/api/platform/applications"), wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { id } = paramsSchema.parse(req.params);
  const create = createQuerySchema.parse(req.query.create) === "true";
  const body = parseRegistration(
    create ? applicationCatalogueCreateSchema : registerApplicationPanelUsesRequestSchema,
    req.body,
    `Application '${id}'`,
  );
  const locale = getLocaleFromRequest(req) || credentials.locale;
  const scopedCredentials = locale ? { ...credentials, locale } : credentials;
  const java = applicationCatalogueClient(scopedCredentials);
  const prepared = await java.prepareSourcePublication(id, body, create);
  const references = parseRegistration(applicationPanelReferencesRequestSchema, prepared.references, "Application registration");
  if (references.domainId !== owner.domainId || references.applicationId !== id) {
    throw new HttpError(502, "Prepared registration belongs to a different application or domain", "APPLICATION_REGISTRATION_MISMATCH");
  }
  await validateApplicationPanelReferences({ ...references, registrant: scopedCredentials }, locale);
  const candidates = references.initialOpenEntries?.length
    ? await readInitialEntryCandidates(owner.domainId, references.initialOpenEntries, locale)
    : [];
  const data = await java.publishPanelUses(id, prepared, candidates);
  res.json({ success: true, data });
}));
