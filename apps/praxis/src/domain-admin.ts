import crypto from "node:crypto";
import { Router, type NextFunction, type Request, type Response } from "express";
import { z } from "zod";
import {
  DomainProvisioner,
  DomainProvisionInputError,
  provisionDomainSchema,
} from "./domain-provisioner.js";
import type { PraxisDomainStore } from "./domain-store.js";
import { DomainNotConfiguredError, type DomainRuntime, type PraxisDomains } from "./domains.js";
import type { Ledger } from "./ledger.js";
import { terminateWorkflowActiveRuns } from "./run-termination.js";

const terminateRunsSchema = z
  .object({
    cause: z.enum(["superseded", "deactivated", "deleted"]),
    newVersion: z.number().int().positive().optional(),
    locale: z.string().trim().min(1).max(32).optional(),
  })
  .superRefine((value, ctx) => {
    if (value.cause === "superseded" && value.newVersion === undefined) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: "newVersion is required when cause is superseded",
        path: ["newVersion"],
      });
    }
  });

export interface DomainAdminOptions {
  adminToken: string | undefined;
  store: PraxisDomainStore;
  provisioner: DomainProvisioner;
  domains: PraxisDomains;
  ledger?: Pick<
    Ledger,
    "countActiveWorkflowRuns" | "listActiveWorkflowRunIds" | "cancelRun" | "withRunLock"
  >;
  defaultLanguage?: string;
}

export function createDomainAdminRouter(options: DomainAdminOptions): Router {
  const router = Router();

  router.use((request, response, next) => {
    if (!options.adminToken) {
      response.status(404).json({ error: "Domain provisioning is not enabled" });
      return;
    }
    const presented = request.header("x-ontopraxis-admin-token") ?? "";
    if (!sameSecret(presented, options.adminToken)) {
      response.status(401).json({ error: "Invalid Praxis admin token" });
      return;
    }
    next();
  });

  router.get("/", asyncRoute(async (_request, response) => {
    response.json({ domains: await options.store.list() });
  }));

  router.get("/:domainId/reader-connection", asyncRoute(async (request, response) => {
    const domainId = request.params.domainId;
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    const domain = await options.store.get(domainId);
    if (!domain) {
      response.status(404).json({ error: "Domain is not registered" });
      return;
    }
    if (domain.status !== "active") {
      response.status(409).json({ error: `Domain is ${domain.status}, not active` });
      return;
    }
    if (!domain.readerRole || !domain.config.readerPassword) {
      response.status(409).json({ error: "Domain reader credentials are unavailable" });
      return;
    }
    const database = await options.store.databaseName();
    if (!database) {
      response.status(500).json({ error: "Praxis database name is unavailable" });
      return;
    }
    response.json({
      domainId: domain.domainId,
      schemaName: domain.schemaName,
      database,
      readerRole: domain.readerRole,
      readerPassword: domain.config.readerPassword,
    });
  }));

  router.put("/:domainId", asyncRoute(async (request, response) => {
    const domainId = request.params.domainId;
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    const input = provisionDomainSchema.parse(request.body);
    const result = await options.provisioner.provision(domainId, input);
    await options.domains.refresh();
    response.status(200).json({
      domainId: result.domain.domainId,
      schemaName: result.domain.schemaName,
      status: result.domain.status,
      readerRole: result.domain.readerRole,
      revision: result.domain.revision,
      ...(result.readerPasswordGenerated
        ? { readerPassword: result.domain.config.readerPassword }
        : {}),
    });
  }));

  router.delete("/:domainId", asyncRoute(async (request, response) => {
    const domainId = request.params.domainId;
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    const result = await options.provisioner.deprovision(domainId, {
      beforeDrop: () => {
        options.domains.remove(domainId);
      },
    });
    await options.domains.refresh();
    response.json({
      domainId: result.domainId,
      status: "deleted",
      schemaName: result.schemaName,
      readerRole: result.readerRole,
    });
  }));

  router.get("/:domainId/workflows/:workflowId/active-runs/count", asyncRoute(async (request, response) => {
    const domainId = request.params.domainId?.trim();
    const workflowId = request.params.workflowId?.trim();
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    if (!workflowId) throw new DomainProvisionInputError("workflowId is required");
    if (!options.ledger) {
      response.status(503).json({ error: "Workflow ledger is not available" });
      return;
    }
    const runtime = await resolveOptionalDomainRuntime(options.domains, domainId);
    if (!runtime) {
      response.json({ domainId, workflowId, count: 0 });
      return;
    }
    const count = await options.ledger.countActiveWorkflowRuns(domainId, workflowId);
    response.json({ domainId, workflowId, count });
  }));

  router.post("/:domainId/workflows/:workflowId/terminate-runs", asyncRoute(async (request, response) => {
    const domainId = request.params.domainId?.trim();
    const workflowId = request.params.workflowId?.trim();
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    if (!workflowId) throw new DomainProvisionInputError("workflowId is required");
    if (!options.ledger) {
      response.status(503).json({ error: "Workflow ledger is not available" });
      return;
    }
    const input = terminateRunsSchema.parse(request.body ?? {});
    const runtime = await resolveOptionalDomainRuntime(options.domains, domainId);
    if (!runtime) {
      response.json({
        domainId,
        workflowId,
        cause: input.cause,
        ...(input.cause === "superseded" && input.newVersion !== undefined
          ? { newVersion: input.newVersion }
          : {}),
        terminatedCount: 0,
        terminatedRunIds: [],
      });
      return;
    }
    const result = await terminateWorkflowActiveRuns(options.ledger, runtime, workflowId, {
      cause: input.cause,
      newVersion: input.newVersion,
      locale: input.locale ?? request.header("accept-language") ?? null,
      defaultLanguage: options.defaultLanguage,
    });
    response.json(result);
  }));

  router.use((error: unknown, _request: Request, response: Response, _next: NextFunction) => {
    if (error instanceof z.ZodError) {
      response.status(400).json({ error: error.issues[0]?.message ?? "Invalid domain input" });
      return;
    }
    if (error instanceof DomainProvisionInputError) {
      response.status(400).json({ error: error.message });
      return;
    }
    response.status(500).json({
      error: error instanceof Error ? error.message : String(error),
    });
  });

  return router;
}

export function sameSecret(presented: string, expected: string): boolean {
  const left = Buffer.from(presented);
  const right = Buffer.from(expected);
  return left.length === right.length && crypto.timingSafeEqual(left, right);
}

function asyncRoute(
  handler: (request: Request, response: Response) => Promise<void>,
) {
  return (request: Request, response: Response, next: NextFunction) => {
    void handler(request, response).catch(next);
  };
}

async function resolveOptionalDomainRuntime(
  domains: PraxisDomains,
  domainId: string,
): Promise<DomainRuntime | null> {
  try {
    return domains.get(domainId);
  } catch (error) {
    if (!(error instanceof DomainNotConfiguredError)) throw error;
  }
  await domains.refreshDomain(domainId);
  try {
    return domains.get(domainId);
  } catch (error) {
    if (error instanceof DomainNotConfiguredError) return null;
    throw error;
  }
}
