import type { RuntimeEngineCatalog } from "@ontomato/contracts/agent-runtime";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";

export const unavailableEngineMessage = "The selected execution engine is not available in this deployment";

export async function readEngineCatalog(domainId?: string): Promise<RuntimeEngineCatalog> {
  return new RuntimeClient(domainId).engines();
}

export function isEngineInstalled(catalog: RuntimeEngineCatalog, engine: string): boolean {
  return catalog.engines.some((entry) => entry.id === engine);
}

function needsEngineValidation(
  engine: string | null | undefined,
  oldEngine: string | null | undefined,
): engine is string {
  return engine != null && engine !== oldEngine;
}

/** Whether a newly created or changed non-null engine is allowed against the runtime's installed catalog; unchanged stored values pass. */
export function isEngineSelectionAllowed(
  catalog: RuntimeEngineCatalog,
  engine: string | null | undefined,
  oldEngine: string | null | undefined = undefined,
): boolean {
  return !needsEngineValidation(engine, oldEngine) || isEngineInstalled(catalog, engine);
}

/** Validate a newly created or changed non-null engine against the runtime's installed catalog; leave unchanged stored values alone. */
export async function validateEngineSelection(
  domainId: string,
  engine: string | null | undefined,
  oldEngine: string | null | undefined = undefined,
  catalog?: RuntimeEngineCatalog,
): Promise<void> {
  if (!needsEngineValidation(engine, oldEngine)) return;
  const resolved = catalog ?? (await readEngineCatalog(domainId));
  if (!isEngineSelectionAllowed(resolved, engine, oldEngine)) {
    throw new HttpError(400, unavailableEngineMessage, "INVALID_REQUEST");
  }
}
