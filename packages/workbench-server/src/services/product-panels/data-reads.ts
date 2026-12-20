import { isDomainOwnedComponent } from "@ontomato/contracts/component-reference";
import { appsSdkComponentDatum } from "@ontomato/contracts/apps-sdk";
import { z } from "zod";
import type { ProductPanelReadRequest, ProductPanelReadResponse } from "@ontomato/contracts/panel-host";
import { matchesDirectPanelValue, panelObjectRefSchema, panelOperationId } from "@ontomato/contracts/panel-manifest";
import type { PanelFileInput } from "@ontomato/contracts/panel-upload";
import type { PanelReadResultShape } from "@ontomato/contracts/panel-read-results";
import {
  authoredReadParameterSource, directOwnerRead, directReadDeclaration, panelReadParameterId, panelReadParameterSchemas,
  projectionReadReference, readParameterUsesStateField, stagedReadUploadSource,
  type DirectProjectionData,
} from "@ontomato/contracts/panel-projection";
import { publicReadSignature } from "@ontomato/contracts/platform-read-declarations";
import type { PlatformReadDeclaration } from "@ontomato/contracts/platform-object-types";
import type { ProductPanel, ProductProjection } from "@ontomato/contracts/product-panels";
import { tApp, tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { BackendUnavailableError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { ObjectDefinition } from "../product-governance/authorization";
import { readProjectionComponent } from "./component-catalogue";
import { resolvePinnedInputs } from "./input-wiring";
import { PanelReadBatchCache, requireRegisteredPanelRoot, resolvePanelMemberPath, type PanelUseCollector } from "./member-path";
import { unwrapReadDirective } from "./read-directive";
import { forbiddenReadResponse, RegisteredDataReadFailure, type PanelReadSelection } from "./registered-data-read";
import { currentDefinition } from "./access";
import { declaredPanelUpload } from "./direct-operations";
import { resolveStagedUploads } from "./upload-store";

type ReadInputs = ProductPanelReadRequest["inputs"];
type ReadMember = ProductPanel["manifest"]["members"][string];

export function panelReadUseCollector(domainId: string, defer?: true) {
  const uses = new Map<string, ObjectDefinition>();
  const collect: PanelUseCollector = (kind, row) => {
    // Only records from the owner's builtin tables have a null domain for panels and projections.
    if (kind === "component" || row.domainId !== null) {
      const definition = currentDefinition(kind, row, domainId);
      uses.set(JSON.stringify(definition.target), definition);
    }
    return defer;
  };
  return { uses, collect };
}

export async function resolveReadMember(
  owner: ProductOwner, viewer: AssistantCredentials, request: ProductPanelReadRequest, batchCache?: PanelReadBatchCache,
  collectUse?: PanelUseCollector,
) {
  const { source, memberPath } = request;
  if (source.kind === "candidate") {
    const { resolvePanelCandidateMember } = await import("../workspaces/panel-candidate");
    const { panel, member, projection } = await resolvePanelCandidateMember(owner, viewer, source.workspace, memberPath);
    return { member, projection, panel, inputs: request.inputs, viewer };
  }
  if (source.kind === "app-candidate") {
    const { resolveApplicationPreviewMember } = await import("../app-builder/preview-service");
    const { panel, member, projection, entryApplication, entry, frameRoot, trail } = await resolveApplicationPreviewMember(
      owner, viewer, source.app.id, source.app, memberPath,
    );
    const inputs = { ...request.inputs };
    const pinned = resolvePinnedInputs(entry, trail, member, frameRoot);
    for (const [name, value] of pinned) {
      if (value === undefined) delete inputs[name];
      else inputs[name] = value as ReadInputs[string];
    }
    return { member, projection, panel, inputs, viewer, entryApplication };
  }

  const { uses, collect } = panelReadUseCollector(owner.domainId);
  const useCollector = collectUse ?? collect;
  const { panel, entry } = await requireRegisteredPanelRoot(owner, viewer, source, { batchCache, collectUse: useCollector });
  const placement = await resolvePanelMemberPath(owner, viewer, panel, memberPath, entry, undefined, batchCache, undefined, useCollector, source);
  if (placement.kind !== "projection")
    throw new HttpError(403, "The member path does not select a projection", "PANEL_MEMBER_FORBIDDEN");
  const inputs = { ...request.inputs };
  const pinned = resolvePinnedInputs(entry, placement.trail, placement.member, source.kind === "frame");
  for (const [name, value] of pinned) {
    if (value === undefined) delete inputs[name];
    else inputs[name] = value as ReadInputs[string];
  }
  return { ...placement, inputs, viewer };
}

export function effectiveInputs(
  projection: ProductProjection, member: ReadMember, submitted: ReadInputs,
): ReadInputs {
  const values = { ...submitted };
  for (const [name, ref] of Object.entries(member.inputs ?? {})) {
    if ("literal" in ref) values[name] = ref.literal;
  }
  for (const [name, value] of Object.entries(values)) {
    if (!Object.hasOwn(projection.inputs, name)) {
      const implicit = Object.values(projection.data).some(datum => {
        const source = authoredReadParameterSource(datum.params, name, member);
        return source && ("state" in source || "output" in source) && panelReadParameterId(directReadDeclaration(projection, datum)!, name);
      });
      if (!implicit) throw new HttpError(400, `Unknown projection input: ${name}`, "PANEL_INPUT_UNKNOWN");
      continue;
    }
    const type = projection.inputs[name];
    if (type.kind !== "json" && !matchesDirectPanelValue(type, value))
      throw new HttpError(400, `Invalid projection input: ${name}`, "PANEL_INPUT_TYPE_MISMATCH");
  }
  return values;
}

const extendedApplicationScopeSchema = z.enum(["visible", "maintainable", "mine", "shared"]);
function parseReadParameter(parameter: keyof typeof panelReadParameterSchemas, value: unknown): unknown {
  if (parameter === "applicationScope") return extendedApplicationScopeSchema.parse(value);
  return panelReadParameterSchemas[parameter].parse(value);
}

async function readParameters(
  projection: ProductProjection, member: ReadMember, dataName: string, data: DirectProjectionData,
  declaration: PlatformReadDeclaration, inputs: ReadInputs, runtimeParams: ProductPanelReadRequest["runtimeParams"],
  viewer: AssistantCredentials, resolvedComponent?: Awaited<ReturnType<typeof readProjectionComponent>>,
) {
  const resolved = new Map<string, unknown>();
  const runtime = Object.entries(runtimeParams ?? {});
  if (runtime.length || isDomainOwnedComponent(projection.componentId)) {
    const component = resolvedComponent ?? await readProjectionComponent(projection.componentId, undefined, { domainId: projection.domainId, credentials: viewer });
    if (!component && isDomainOwnedComponent(projection.componentId))
      throw new HttpError(404, "Domain component is unavailable", "PANEL_COMPONENT_UNAVAILABLE");
    const names = appsSdkComponentDatum(component?.data, dataName)?.runtimeParams ?? [];
    for (const [name, value] of runtime) {
      const parameter = panelReadParameterId(declaration, name);
      if (!parameter || parameter === "stagedFiles" || !names.includes(name))
        throw new HttpError(400, `Runtime parameter '${name}' is not declared for data '${dataName}'`, "PANEL_RUNTIME_PARAMETER_UNKNOWN");
      if (value == null) continue;
      const parsed = parseReadParameter(parameter, value);
      if (!authoredReadParameterSource(data.params, name, member)) resolved.set(name, parsed);
    }
  }
  const selectionInput = "object" in data.source && "input" in data.source.object ? data.source.object.input : undefined;
  const authored = new Set([...Object.keys(data.params), ...Object.keys(member.inputs ?? {}), ...Object.keys(member.outputs ?? {})]);
  for (const name of authored) {
    // An input port consumed by `data.source.object` (such as `target` wired to panel state) selects the target
    // object for `readSelection`, and declared projection ports unmapped in `data.params` are not implicit owner
    // parameters.
    if (
      !Object.hasOwn(data.params, name)
      && (name === selectionInput
        || (declaration.parameterMode === "owner"
          && (Object.hasOwn(projection.inputs, name) || Object.hasOwn(projection.outputs, name))))
    ) {
      continue;
    }
    const source = authoredReadParameterSource(data.params, name, member);
    const parameter = panelReadParameterId(declaration, name);
    if (!source || !parameter) continue;
    const value = "literal" in source ? source.literal : inputs["input" in source ? source.input : name];
    if (value != null) resolved.set(name, parseReadParameter(parameter, value));
    else if (readParameterUsesStateField(source, member))
      throw new HttpError(400, `Missing read parameter: ${name}`, "PANEL_INPUT_REQUIRED");
  }
  return Object.fromEntries(resolved);
}

function readSelection({ source, read }: DirectProjectionData, inputs: ReadInputs): PanelReadSelection {
  if ("type" in source) return {
    kind: source.type.kind === "PlatformObjectType"
      ? "platform"
      : source.type.kind === "Interface"
        ? "interface"
        : "customer",
    typeId: source.type.id, method: read,
  };
  const value = "literal" in source.object ? source.object.literal : inputs[source.object.input];
  if (value == null) throw new HttpError(400, "Select an object before reading its data", "PANEL_SELECTION_REQUIRED");
  const { className, primaryKey } = panelObjectRefSchema.parse(value);
  return { kind: className.startsWith("platform:") ? "platform" : "customer", typeId: className, method: read, primaryKey };
}

type ReadPlacement = { member: ReadMember; projection: ProductProjection; slot: string };

export async function prepareProjectionDataRead(
  viewer: AssistantCredentials,
  { member, projection, slot }: ReadPlacement,
  dataName: string,
  submittedInputs: ReadInputs,
  runtimeParams?: ProductPanelReadRequest["runtimeParams"],
  resolvedComponent?: Awaited<ReturnType<typeof readProjectionComponent>>,
  shared = false,
) {
  const inputs = effectiveInputs(projection, member, submittedInputs);
  if (!Object.hasOwn(projection.data, dataName)) {
    throw new HttpError(
      400,
      `Member ${JSON.stringify(slot)} does not declare dataName ${JSON.stringify(dataName)}. Declared data names: ${JSON.stringify(Object.keys(projection.data))}.`,
      "PANEL_DATA_NAME_UNKNOWN",
    );
  }
  const data = projection.data[dataName];
  const ownerRead = directOwnerRead(projection, data);
  if (shared && ownerRead?.shareable !== true)
    throw new RegisteredDataReadFailure({ status: "forbidden", reason: tForLocale(viewer.locale, "share.readUnavailable") });
  if (!ownerRead) {
    throw new HttpError(422, `Read '${data.read}' is not registered for datum '${dataName}'`, "PANEL_READ_UNAVAILABLE");
  }
  const selection = shared ? readSelection(data, inputs) : undefined;
  if (selection && projectionReadReference(projection, data.source)?.id !== selection.typeId)
    throw new RegisteredDataReadFailure({ status: "forbidden", reason: tForLocale(viewer.locale, "share.readUnavailable") });
  const declaration = publicReadSignature(ownerRead);
  const params = await readParameters(projection, member, dataName, data, declaration, inputs, runtimeParams, viewer, resolvedComponent);
  if (declaration.parameterMode === "fixed") {
    for (const name of declaration.requiredParams ?? [])
      if (!Object.hasOwn(params, name)) throw new HttpError(400, `Missing read parameter: ${name}`, "PANEL_INPUT_REQUIRED");
  }
  return { declaration, inputs, params, selection: selection ?? readSelection(data, inputs) };
}

/** Resolve the read parameter against the upload placement admitted by the operation owner. */
export async function resolveStagedReadParameters(
  viewer: ProductOwner, credentials: AssistantCredentials,
  request: Extract<ProductPanelReadRequest, { dataName: string }>,
  placement: ReadPlacement & { panel: Pick<ProductPanel, "manifest"> },
  declaration: PlatformReadDeclaration, params: Record<string, unknown>,
) {
  const { source } = request;
  const parameters = declaration.parameterMode === "fixed" ? Object.entries(declaration.params) : [];
  for (const [name, type] of parameters) {
    if (type !== "stagedFiles" || !Object.hasOwn(params, name)) continue;
    const upload = stagedReadUploadSource(placement.projection.data[request.dataName], name, placement.member, placement.panel.manifest.members);
    if (!upload || (source.kind !== "registered" && source.kind !== "frame"))
      throw new HttpError(422, "Staged files require a declared upload member in a published panel", "PANEL_UPLOAD_SOURCE_REQUIRED");
    const path = [...request.memberPath.slice(0, -1), { member: upload.member }];
    const operation = {
      applicationId: source.applicationId, useId: source.useId,
      ...(source.kind === "frame" && { root: source.kind }),
      operationId: panelOperationId(path.map(segment => segment.member), upload.operation),
      ...(path.length > 1 && { memberPath: path as typeof request.memberPath }),
    };
    const declared = await declaredPanelUpload(viewer, credentials, operation, upload.input);
    const references = params[name] as PanelFileInput[];
    const files = await resolveStagedUploads(viewer, operation, declared, references, credentials.locale);
    params[name] = { references, files: files.map(file => file.staged) };
  }
}

/** Validate the data owner's answer once, using the shape resolved from the requested read. */
export function projectionDataReadOutcome(resultShape: PanelReadResultShape, result: unknown): ProductPanelReadResponse {
  const { value, directive } = unwrapReadDirective(result);
  const readyValue = resultShape.schema.parse(value) as Extract<ProductPanelReadResponse, { status: "ready" }>["value"];
  if (resultShape.empty?.(readyValue) && directive?.rereadAfterMs === undefined) return { status: "empty" };
  return { status: "ready", value: readyValue, ...directive };
}

/** The record type a list's rows fall back to when a row names none: the read's declared row type, else its source's. */
export function rowFallbackClassName(projection: ProductProjection, dataName: string, declaration: PlatformReadDeclaration) {
  if (declaration.rowType) return declaration.rowType;
  const datum = projection.data[dataName];
  if (!datum) return undefined;
  if ("type" in datum.source) return datum.source.type.id;
  if ("literal" in datum.source.object) return datum.source.object.literal.className;
  const input = projection.inputs[datum.source.object.input];
  return input?.kind === "object" ? input.objectType : undefined;
}

export function panelMemberReadRefusal(error: unknown): ProductPanelReadResponse | undefined {
  if (error instanceof RegisteredDataReadFailure) return error.response;
  if (error instanceof HttpError && error.status === 403) {
    return forbiddenReadResponse(error, error.message || tApp("foundation.error.unauthorized"));
  }
  if (error instanceof HttpError && error.status === 401) {
    return {
      status: "error",
      error: normalizeErrorBody(new HttpError(401, tApp("foundation.error.unauthorized"), "UNAUTHENTICATED"), { status: 401, source: "workbench" }),
    };
  }
  if (error instanceof HttpError && (error.code === "GRAPH_VERSION_CHANGED"
    || error.code === "NO_VISIBLE_FIELDS" || error.code === "NO_READABLE_OBJECT_KEY")) {
    return {
      status: "error",
      error: normalizeErrorBody(error, { status: error.status, source: "workbench" }),
    };
  }
  if (error instanceof HttpError || error instanceof BackendUnavailableError || error instanceof z.ZodError || error instanceof SyntaxError)
    return {
      status: "error",
      error: normalizeErrorBody(error, {
        status: error instanceof HttpError ? error.status : error instanceof BackendUnavailableError ? 503 : 400,
        source: "workbench",
      }),
    };
}
