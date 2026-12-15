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

/** Validate a newly created or changed non-null engine against the runtime's installed catalog; leave unchanged stored values alone. */
export async function validateEngineSelection(
  domainId: string,
  engine: string | null | undefined,
  oldEngine: string | null | undefined = undefined,
): Promise<void> {
  if (engine == null || engine === oldEngine) return;
  const catalog = await readEngineCatalog(domainId);
  if (!isEngineInstalled(catalog, engine)) {
    throw new HttpError(400, unavailableEngineMessage, "INVALID_REQUEST");
  }
}
