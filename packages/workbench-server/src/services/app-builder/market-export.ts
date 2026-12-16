import AdmZip from "adm-zip";
import type { z } from "zod";
import type { MarketExportPreview, marketApplicationExportRequestSchema } from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { verifyCredentialIdentity } from "../../identity/credential-identity";
import { resolveLocale } from "../../i18n";
import { parseComponentPackageRef } from "@ontomato/contracts/component-reference";
import { METRIC_CHART_COMPONENT } from "@ontomato/contracts/product-panels";
import { createOntologyModelReadAdapter } from "../ontology-model/model-reads";
import { readBuildInfo } from "../../content/build-info";
import { PlatformOntologyOwnerReaders, type OwnerReadResult } from "../platform-ontology/owners";
import { readSkillView } from "../skills/view";
import { readPolicyWorkbenchObjects } from "../governance/policy-catalog";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import type { AssistantOwner } from "../assistant/store";
import { MARKET_MANIFEST_NAME, MarketPackageError, marketPayloadChecksum, marketPlatformCore, marketSlug, parseMarketManifest } from "../market/manifest";
import { createApplicationPackage, inspectApplicationPayload } from "./application-package";
import { applicationInputSlots, canDisableApplicationUsePoint, validateApplicationInputs } from "./market-inputs";
import { readApplicationExport } from "./package-service";
import { decodeFileText } from "./source-codec";

async function prepareExport(owner: AssistantOwner, credentials: AssistantCredentials, appId: string) {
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
      slot.title = field.label;
    }
  }
  if (slots.some(slot => ["PANEL", "PROJECTION", "COMPONENT", "AGENT"].includes(slot.inputType))) {
    const { catalog } = await readPolicyWorkbenchObjects(owner.domainId, credentials.locale);
    const byType = { PANEL: catalog.panels, PROJECTION: catalog.projections, COMPONENT: catalog.components, AGENT: catalog.agents };
    for (const slot of slots) {
      const items = byType[slot.inputType as keyof typeof byType];
      const match = items?.find(item => item.id === slot.constraints.sourceId);
      if (match) slot.title = match.label;
    }
  }
  const kinds = new Set(slots.map(slot => slot.inputType));
  const native = new PlatformOntologyOwnerReaders(owner, credentials);
  function assignLabels(kind: string, items: readonly { id: string; name: string }[]) {
    const byId = new Map(items.map(item => [item.id, item.name]));
    for (const slot of slots.filter(input => input.inputType === kind)) {
      const label = byId.get(String(slot.constraints.sourceId));
      if (label) slot.title = label;
    }
  }
  function answer<T>(result: OwnerReadResult<T>): T {
    if (!result.ok) throw new HttpError(result.status === "refused" ? 403 : 502, result.reason, "MARKET_INPUT_OWNER_UNAVAILABLE");
    return result.data;
  }
  if (kinds.has("ACTION")) assignLabels("ACTION", answer(await native.actions()));
  if (kinds.has("METRIC")) assignLabels("METRIC", answer(await native.metricViews()));
  if (kinds.has("OBJECT_TYPE")) assignLabels("OBJECT_TYPE",
    (await createOntologyModelReadAdapter(owner, credentials).objectTypeOptions()).options
      .map(item => ({ id: String(item.value), name: item.label })));
  if (kinds.has("COMPONENT_PACKAGE")) assignLabels("COMPONENT_PACKAGE",
    slots.filter(slot => slot.inputType === "COMPONENT_PACKAGE").map(slot => {
      const id = String(slot.constraints.sourceId);
      return { id, name: parseComponentPackageRef(id).name };
    }));
  if (kinds.has("SKILL")) assignLabels("SKILL", (await readSkillView(owner.domainId, credentials)).registry.getSkills()
    .map(entry => ({ id: entry.skill.name, name: entry.skill.name })));
  return { zip, payload, inspected, slots, name };
}

export async function previewMarketApplicationExport(owner: AssistantOwner, credentials: AssistantCredentials, appId: string): Promise<MarketExportPreview> {
  const { inspected, slots, name } = await prepareExport(owner, credentials, appId);
  const { declaration, entry } = inspected.source.application;
  const identity = await verifyCredentialIdentity((credentials.token ?? credentials.apiKey)!, credentials.token ? "token" : "apiKey");
  const publisher = marketSlug(identity.domainName ?? "") || marketSlug(owner.domainId);
  const englishName = Object.entries(declaration.names).find(([locale]) => locale === "en" || locale.startsWith("en-"))?.[1];
  const appSlug = marketSlug(englishName ?? "") || marketSlug(entry.path.split("/").filter(Boolean).at(-1) ?? "") || marketSlug(appId);
  return {
    defaults: {
      id: `${publisher}:application:${appSlug}`,
      version: "1.0.0",
      title: name,
      description: localizedApplicationText(declaration.descriptions, resolveLocale(credentials.locale)) ?? "",
      sourceLevel: "private",
      maintainerName: identity.userName?.trim() || identity.loginCode || "",
      platformRange: `~${marketPlatformCore(readBuildInfo().version)}`,
    },
    slots: slots.map(({ key, title, inputType, constraints, usePoints }) => ({
      key, title, inputType, constraints, usePoints, disableableUsePoints: usePoints.filter(canDisableApplicationUsePoint),
    })),
  };
}

export async function exportMarketApplication(owner: AssistantOwner, credentials: AssistantCredentials, appId: string,
  request: z.infer<typeof marketApplicationExportRequestSchema>) {
  const { zip, payload, inspected, slots } = await prepareExport(owner, credentials, appId);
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
      inputs: slots.map(slot => {
        const supplement = supplements[slot.key];
        return { ...slot, ...supplement,
          ...(supplement?.required === false && supplement.disableWhenMissing === undefined
            && { disableWhenMissing: slot.usePoints.filter(canDisableApplicationUsePoint) }) };
      }),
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
