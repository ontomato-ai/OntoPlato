import AdmZip from "adm-zip";
import type { z } from "zod";
import type { marketApplicationExportRequestSchema } from "@ontomato/contracts/market";
import { METRIC_CHART_COMPONENT } from "@ontomato/contracts/product-panels";
import { createOntologyModelReadAdapter } from "../ontology-model/model-reads";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import type { AssistantOwner } from "../assistant/store";
import { MARKET_MANIFEST_NAME, MarketPackageError, marketPayloadChecksum, parseMarketManifest } from "../market/manifest";
import { createApplicationPackage, inspectApplicationPayload } from "./application-package";
import { applicationInputSlots, validateApplicationInputs } from "./market-inputs";
import { readApplicationExport } from "./package-service";
import { decodeFileText } from "./source-codec";

export async function exportMarketApplication(owner: AssistantOwner, credentials: AssistantCredentials, appId: string,
  request: z.infer<typeof marketApplicationExportRequestSchema>) {
  const { name, files, sdk } = await readApplicationExport(owner, credentials, appId);
  const portable = files.filter(file => !/^projections\/[^/]+\.json$/u.test(file.path) ||
    JSON.parse(decodeFileText(file)).componentId !== METRIC_CHART_COMPONENT);
  const zip = new AdmZip(createApplicationPackage(name, portable, sdk, credentials.locale));
  const payload = new Map(zip.getEntries().map(entry => [entry.entryName, entry.getData()]));
  const inspected = inspectApplicationPayload(payload, sdk, credentials.locale);
  const slots = applicationInputSlots(inspected);
  if (slots.some(slot => slot.inputType === "FIELD")) {
    const fields = await createOntologyModelReadAdapter(owner, credentials).list("platform:Attribute");
    for (const slot of slots.filter(input => input.inputType === "FIELD")) {
      const field = fields.find(row => row.fields.className === slot.constraints.objectType && row.fields.name === slot.constraints.sourceId);
      if (!field) throw new HttpError(409, `Cannot export application field ${slot.constraints.sourceId}`, "MARKET_APPLICATION_INPUT_UNAVAILABLE");
      slot.constraints.fieldType = field.fields.type;
    }
  }
  const { inputs: supplements = {}, ...release } = request;
  const known = new Set(slots.map(slot => slot.key));
  for (const key of Object.keys(supplements)) {
    if (!known.has(key)) throw new HttpError(400, `Unknown application input: ${key}`, "MARKET_APPLICATION_INPUT_INVALID");
  }
  try {
    const manifest = parseMarketManifest({
      ...release,
      kind: "application",
      provides: inspected.source.application.panelUses.map(entry => entry.id),
      inputs: slots.map(slot => ({ ...slot, ...supplements[slot.key] })),
      checksum: marketPayloadChecksum(payload),
    });
    validateApplicationInputs(inspected, manifest.inputs);
    zip.addFile(MARKET_MANIFEST_NAME, Buffer.from(JSON.stringify(manifest, null, 2)));
    return zip.toBuffer();
  } catch (error) {
    if (error instanceof MarketPackageError) throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    throw error;
  }
}
