import { METRIC_VIEW } from "@ontomato/contracts/platform-object-identifiers";
import { previewPanelCredentials, verifiedPanelCredentials } from "../../infrastructure/personal-identity";
import { customerOntologyReads, platformObjectTypes, platformReadResultShapes } from "@ontomato/contracts/platform-object-types";
import type { ProductPanelReadRequest, ProductPanelReadResponse, ProductPanelReadSource } from "@ontomato/contracts/panel-host";
import type { PanelRecord, PanelRecordQuery } from "@ontomato/contracts/panel-projection";
import type { PlatformReadDeclaration } from "@ontomato/contracts/platform-read-declarations";
import { ZodError } from "zod";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import { requireFormFieldNames } from "../../utils/form-field-names";
import type { ProductOwner } from "../product-governance/service-authentication";
import { createLogger } from "../../logging/logger";
import { withPanelReadRegistration } from "./application-use";
import {
  effectiveInputs, panelMemberReadRefusal, panelReadUseCollector, prepareProjectionDataRead, projectionDataReadOutcome, resolveReadMember,
  resolveStagedReadParameters, rowFallbackClassName,
} from "./data-reads";
import { locateViaJava, readViaJava, stableJson, type JavaBatchRead, type JavaPanelLocateRef, type JavaPanelReadResult } from "./java-panel-reads";
import { PanelReadBatchCache, type PanelPlacementPolicy } from "./member-path";
import { planRowOperations } from "./operation-availability";
import { boundProjectionOperations } from "./operation-bindings";
import {
  defaultOwnerReadPlan, forbiddenReadResponse, javaAppendContinuousRead, javaAppendItem, javaReadItem, readyPayload, RegisteredDataReadFailure, registeredDataReadKey,
  type PanelReadSelection, type RegisteredDataReadContext, type RegisteredDataReadPlan, type RegisteredDataReadRegistration,
} from "./registered-data-read";
import { registeredDataReads } from "./registered-data-reads";
import { prepareRegisteredOperationRead } from "./registered-operation-reads";

type RegisteredSource = Extract<ProductPanelReadSource, { kind: "registered" | "frame" }>;
const logger = createLogger("registered-read-plan");
export type RegisteredDataRead = ProductPanelReadRequest & { source: RegisteredSource };
type RegisteredReadLocation = { protocol: string; headers: Record<string, unknown> };
type PanelReadPath = JavaBatchRead;

function entryKey({ applicationId, useId, kind }: JavaPanelLocateRef) {
  return JSON.stringify([applicationId, useId, kind ?? "registered"]);
}

const registeredByTypeAndMethod = new Map(registeredDataReads.flatMap(registration =>
  registration.typeId && registration.method ? [[registeredDataReadKey(registration.typeId, registration.method), registration] as const] : []));
const customerRegistration = registeredDataReads.find(registration => registration.kind === "customer");

function registrationFor(selection: { kind: string; typeId: string; method: string }) {
  return selection.kind === "customer" || selection.kind === "interface"
    ? customerRegistration
    : registeredByTypeAndMethod.get(registeredDataReadKey(selection.typeId, selection.method));
}

function refusal(error: unknown): ProductPanelReadResponse {
  if (!(error instanceof HttpError)) throw error;
  if (error.code === "PANEL_DATA_NAME_UNKNOWN") return panelMemberReadRefusal(error)!;
  return error.status === 403
    ? forbiddenReadResponse(error)
    : { status: "error", error: normalizeErrorBody(error, { status: error.status, source: "workbench" }) };
}

function preparationFailure(error: unknown, directResolution = false): ProductPanelReadResponse {
  if (error instanceof ZodError || error instanceof URIError)
    return {
      status: "error",
      error: normalizeErrorBody(
        new HttpError(400, error.message, "PANEL_READ_INPUT_INVALID"),
        { status: 400, source: "workbench", treatAsTechnical: error instanceof URIError },
      ),
    };
  if (error instanceof HttpError) return refusal(error);
  if (directResolution) {
    logger.error("Candidate panel batch item failed", error instanceof Error ? error : undefined);
    return {
      status: "error",
      error: normalizeErrorBody(error, { status: 503, source: "workbench", treatAsTechnical: true }),
    };
  }
  return refusal(error);
}

function withRequestedRowOperations(
  items: readonly RegisteredDataReadPlan["reads"][number][], rowOperations: readonly string[],
): RegisteredDataReadPlan["reads"] {
  if (!rowOperations.length) return items;
  const [first, ...rest] = items;
  if (!first?.call)
    throw new HttpError(422, "The row list owner cannot carry row operation conclusions", "PANEL_OPERATION_READ_UNAVAILABLE");
  return [{ ...first, call: { ...first.call, rowOperations } }, ...rest];
}

function planOwnerDataRead(
  context: RegisteredDataReadContext, declaration: PlatformReadDeclaration | undefined,
  registration: RegisteredDataReadRegistration | undefined,
): RegisteredDataReadPlan | Promise<RegisteredDataReadPlan> {
  if (declaration?.parameterMode === "fixed" && declaration.params.values === "panelFormValues"
    && declaration.result === "panelFormDescription") {
    requireFormFieldNames(context.params.values, "values");
  }
  if (registration) return registration.plan(context);
  return defaultOwnerReadPlan(context);
}

/** Build the execution plan only after the entry owner has authenticated this request and returned its facts. */
export async function prepareRegisteredDataReads(
  credentials: AssistantCredentials, reads: readonly ProductPanelReadRequest[],
  { location, owner, shared = false, placementPolicy, includeRowOperations = true }: {
    location?: RegisteredReadLocation;
    owner?: ProductOwner;
    shared?: boolean;
    includeRowOperations?: boolean;
    placementPolicy?: PanelPlacementPolicy;
  } = {},
) {
  const refs = [...new Map(reads.flatMap(request => {
    const { source } = request;
    if (source.kind !== "registered" && source.kind !== "frame") return [];
    const ref: JavaPanelLocateRef = { applicationId: source.applicationId, useId: source.useId, ...(source.kind === "frame" && { kind: source.kind }) };
    return [[entryKey(ref), ref] as const];
  })).values()];
  const requestPreview = credentials.executionKind === "preview";
  const requestCredentials = requestPreview ? previewPanelCredentials(credentials) : credentials;
  const located = refs.length ? await locateViaJava(refs, requestCredentials) : undefined;
  const registeredCredentials = verifiedPanelCredentials(requestCredentials, located?.viewer, shared);
  const previewCredentials = requestPreview ? registeredCredentials
    : verifiedPanelCredentials(previewPanelCredentials(credentials), located?.viewer, shared);
  const viewer = located?.viewer ?? owner!;
  const entries = located?.entries ?? [];
  const registrations = new Map(refs.map((ref, index) => [entryKey(ref), entries[index]]));
  const lookup = (source: JavaPanelLocateRef) => {
    const item = registrations.get(entryKey(source))!;
    if (item.kind === "error") throw new HttpError(item.status, item.error, item.code, undefined, { source: "java", params: item.params });
    return item;
  };
  const cache = new PanelReadBatchCache(viewer, registeredCredentials, async source => withPanelReadRegistration(lookup(source).entry),
    placementPolicy, shared,
  );
  const plans = await Promise.all(reads.map(async request => {
    const { source } = request;
    const direct = source.kind === "candidate" || source.kind === "app-candidate";
    const preview = requestPreview || direct;
    const itemCredentials = direct ? previewCredentials : registeredCredentials;
    let panelRegistration: ReturnType<typeof withPanelReadRegistration>["registration"] | undefined;
    let entryApplication: RegisteredDataReadContext["entryApplication"];
    if (!direct) {
      let locatedEntry: ReturnType<typeof lookup>;
      try { locatedEntry = lookup(source); }
      catch (error) { return { ok: false as const, preview, result: refusal(error) }; }
      panelRegistration = withPanelReadRegistration(locatedEntry.entry).registration;
      const { applicationId, includePlatformAgentsInChat } = locatedEntry.entry;
      entryApplication = { applicationId, includePlatformAgentsInChat };
    }
    const { uses, collect: collectUse } = panelReadUseCollector(viewer.domainId, true);
    let previewScope: string | undefined;
    const path = (): PanelReadPath => {
      if (source.kind === "candidate" || source.kind === "app-candidate") return { source: { kind: "direct" }, previewScope };
      return { source, registration: panelRegistration!, uses: [...uses.values()] };
    };
    let resolved: Awaited<ReturnType<typeof resolveReadMember>>;
    try {
      resolved = await resolveReadMember(viewer, itemCredentials, request, cache, collectUse);
      if (direct) {
        // The project/workspace resolver has admitted this source and resolved the actual placement.
        const panelId = "id" in resolved.panel ? resolved.panel.id : null;
        previewScope = stableJson([source, panelId, resolved.projection.id]);
      }
    } catch (error) {
      if (shared && error instanceof HttpError && error.status === 401) throw error;
      return { ok: false as const, preview, result: preparationFailure(error, direct), ...(direct ? {} : { read: path() }) };
    }
    try {
      const placement = { ...resolved, slot: request.memberPath.at(-1)!.member };
      if ("operations" in request) {
        const inputs = effectiveInputs(placement.projection, placement.member, resolved.inputs);
        const { reads, present } = await prepareRegisteredOperationRead(placement, inputs, viewer, itemCredentials);
        const admittedPath = path();
        return {
          ok: true as const, preview, kind: "operations" as const, presentOperations: present, readCount: reads.length,
          // Without facts to read, the placement is still admitted in the batch.
          reads: reads.length ? reads.map(item => ({ ...admittedPath, ...javaReadItem(item) })) : [admittedPath],
        };
      }
      const prepared = await prepareProjectionDataRead(itemCredentials, placement, request.dataName, resolved.inputs,
        request.runtimeParams, "component" in resolved ? resolved.component : undefined, shared);
      const { selection, params, inputs, declaration } = prepared;
      await resolveStagedReadParameters(viewer, itemCredentials, request, placement, declaration, params);
      const registration = registrationFor(selection);
      const resultShape = platformReadResultShapes.get(declaration.result);
      if (!resultShape) {
        return {
          ok: false as const, preview,
          result: {
            status: "error" as const,
            error: normalizeErrorBody(
              new HttpError(500, `Read result '${declaration.result}' has no owner-declared shape`, "PANEL_READ_RESULT_UNDECLARED"),
              { status: 500, source: "workbench", treatAsTechnical: true },
            ),
          },
          read: path(),
        };
      }
      const rows = includeRowOperations && (declaration.result === "panelRecordList" || declaration.result === "panelRecordQuery")
        ? await planRowOperations(boundProjectionOperations(placement.projection), inputs,
          { owner: viewer, credentials: itemCredentials, locale: itemCredentials.locale })
        : undefined;
      const admittedPath = path();
      const application = "entryApplication" in resolved ? resolved.entryApplication : entryApplication;
      const readContext: RegisteredDataReadContext = {
        owner: viewer, credentials: itemCredentials, selection, params, inputs,
        ...(shared && { shared: {
          async readFact(call) {
            const batch = await readViaJava(viewer, [{ ...admittedPath, ...javaReadItem({ call }) }], itemCredentials);
            return readyPayload(batch.results[0]).payload;
          },
        } }),
        entryApplication: application,
        projection: placement.projection, ...(location && { location }),
        // This cache belongs to one viewer and execution identity; scope the owner's key to its admitted placement.
        cache: { read: (key, load) => cache.read(stableJson([preview, application ?? null, admittedPath, key]), load) },
      };
      const dataPlan = await planOwnerDataRead(readContext, declaration, registration);
      const personalPlacement = !shared && !preview && itemCredentials.interactiveLogin === true
        && selection.typeId === METRIC_VIEW && selection.method === "result" && "scope" in resolved
        && resolved.scope === "personal" && resolved.rootBoardPanelId !== undefined
        ? { panelId: resolved.rootBoardPanelId, projectionId: resolved.projection.id } : undefined;
      const readItems = [...withRequestedRowOperations(dataPlan.reads, rows?.requested ?? []), ...rows?.reads ?? []]
        .map(item => {
          const read = javaReadItem(item);
          return { ...admittedPath, ...read,
            ...(personalPlacement && read.call?.type === METRIC_VIEW && read.call.name === "result" && { personalPlacement }) };
        });
      return {
        ok: true as const, preview, kind: "data" as const, reads: readItems, dataPlan, prepared: { ...prepared, resultShape }, readContext,
        rows: rows && { ...rows, rowType: rowFallbackClassName(placement.projection, request.dataName, declaration) },
      };
    } catch (error) {
      if (shared && error instanceof HttpError && error.status === 401) throw error;
      if (shared && error instanceof RegisteredDataReadFailure)
        return { ok: false as const, preview, result: error.response };
      // A path error must not disclose a definition that the reader cannot use.
      return { ok: false as const, preview, result: preparationFailure(error), ...(direct ? {} : { read: path() }) };
    }
  }));
  return { viewer, plans, cache, credentials: registeredCredentials, previewCredentials };
}

function presentationFailure(error: unknown): ProductPanelReadResponse {
  if (error instanceof RegisteredDataReadFailure) return error.response;
  if (error instanceof ZodError) {
    logger.warn(`Panel read owner response failed schema validation issueCount=${error.issues.length}`);
    return {
      status: "error",
      error: normalizeErrorBody(
        new HttpError(502, "Invalid response from the panel read owner", "PANEL_READ_OWNER_RESPONSE_INVALID"),
        { status: 502, source: "workbench", treatAsTechnical: true },
      ),
    };
  }
  if (error instanceof SyntaxError) return panelMemberReadRefusal(error)!;
  if (error instanceof HttpError) return refusal(error);
  throw error;
}

type PreparedDataReads = Awaited<ReturnType<typeof prepareRegisteredDataReads>>;

async function executeJavaReads(
  { viewer, plans, credentials, previewCredentials }: PreparedDataReads,
  paths: (plan: PreparedDataReads["plans"][number]) => readonly PanelReadPath[],
) {
  type Entry = { index: number; read: PanelReadPath };
  const normalEntries: Entry[] = [];
  const previewEntries: Entry[] = [];
  let index = 0;
  for (const plan of plans) {
    const entries = plan.preview ? previewEntries : normalEntries;
    for (const read of paths(plan)) entries.push({ index: index++, read });
  }

  const results: JavaPanelReadResult[] = [];
  async function execute(entries: Entry[], credentials: AssistantCredentials) {
    if (!entries.length) return undefined;
    const batch = await readViaJava(viewer, entries.map(({ read }) => read), credentials);
    entries.forEach((entry, offset) => { results[entry.index] = batch.results[offset]; });
    return batch.viewer;
  }

  const [normalViewer, previewViewer] = await Promise.all([
    execute(normalEntries, credentials),
    execute(previewEntries, previewCredentials),
  ]);
  return { results, normalViewer, previewViewer };
}

/** Resolve all items from Java without starting a new downstream read for a refused item. */
export async function runPreparedDataReads(prepared: PreparedDataReads): Promise<ProductPanelReadResponse[]> {
  const { plans } = prepared;
  const { results, normalViewer, previewViewer } = await executeJavaReads(prepared,
    plan => plan.ok ? plan.reads : plan.read ? [plan.read] : []);
  let index = 0;
  return Promise.all(plans.map(async (plan): Promise<ProductPanelReadResponse> => {
    if (!plan.ok) {
      if (plan.read) {
        index += 1;
        try {
          readyPayload(results[index - 1]!);
        } catch (error) {
          if (error instanceof RegisteredDataReadFailure) return error.response;
          throw error;
        }
      }
      return plan.result;
    }
    const readResults = results.slice(index, index += plan.reads.length);
    try {
      if (plan.kind === "operations") {
        if (!plan.readCount) readyPayload(readResults[0]!);
        return await plan.presentOperations(readResults.slice(0, plan.readCount));
      }
      const dataResults = readResults.slice(0, plan.dataPlan.reads.length);
      const javaViewer = plan.preview ? previewViewer : normalViewer;
      const payload = await plan.dataPlan.present(dataResults, { ...plan.readContext, ...(javaViewer && { javaViewer }) });
      const { declaration, resultShape } = plan.prepared;
      const answer = projectionDataReadOutcome(resultShape, payload);
      if (answer.status !== "ready" || !plan.rows) return answer;
      const rows = declaration.result === "panelRecordList" ? answer.value as PanelRecord[] : (answer.value as PanelRecordQuery).rows;
      const rowOperations = await plan.rows.present(readResults.slice(plan.dataPlan.reads.length), rows, plan.rows.rowType,
        dataResults[0]?.status === "ready" ? dataResults[0].rowOperations : undefined);
      return { ...answer, ...(rowOperations && { rowOperations }) };
    } catch (error) {
      return presentationFailure(error);
    }
  }));
}


type SuccessfulPreparedPlan = Extract<Awaited<ReturnType<typeof prepareRegisteredDataReads>>["plans"][number], { ok: true }>;

/** The same selection rule decides both generic continuous ownership and where its owner admission is admitted. */
function defaultJavaAppendRead(plan: SuccessfulPreparedPlan) {
  if (plan.kind !== "data") return undefined;
  if (registrationFor(plan.readContext.selection)) return undefined;
  if (plan.prepared.declaration.delivery !== "append") return undefined;
  const [read] = plan.reads;
  return read?.call ? read : undefined;
}

/** Admit the current bindings without asking any owner for the data its continuous source will stream. */
export async function admitPreparedDataReads(
  prepared: Awaited<ReturnType<typeof prepareRegisteredDataReads>>,
): Promise<ProductPanelReadResponse[]> {
  const { plans } = prepared;
  const { results } = await executeJavaReads(prepared, plan => {
    if (!plan.ok) return plan.read ? [plan.read] : [];
    if (plan.kind !== "data") return [];
    const [first] = plan.reads;
    if (!first) return [];
    const defaultAppend = defaultJavaAppendRead(plan);
    if (defaultAppend) return [javaAppendItem(defaultAppend, "admit")];
    const { call: _call, personalPlacement: _personalPlacement, ...admission } = first;
    return [admission];
  });
  let index = 0;
  return plans.map((plan): ProductPanelReadResponse => {
    if (!plan.ok) {
      if (!plan.read) return plan.result;
      try { readyPayload(results[index++]!); } catch (error) {
        if (error instanceof RegisteredDataReadFailure) return error.response;
        throw error;
      }
      return plan.result;
    }
    if (plan.kind !== "data") {
      return {
        status: "error",
        error: normalizeErrorBody(new HttpError(400, "Continuous reads are data reads", "PANEL_LIVE_READ_UNAVAILABLE"), { status: 400, source: "workbench" }),
      };
    }
    if (!plan.reads.length) {
      return {
        status: "error",
        error: normalizeErrorBody(new HttpError(400, "Continuous read has no admission item", "PANEL_LIVE_READ_UNAVAILABLE"), { status: 400, source: "workbench" }),
      };
    }
    try {
      readyPayload(results[index++]!);
      return { status: "ready", value: null };
    } catch (error) {
      if (error instanceof RegisteredDataReadFailure) return error.response;
      throw error;
    }
  });
}

/** The continuous registration a prepared read uses: explicit owner delivery first, then the declared Java append. */
export function continuousRegistrationFor(plan: SuccessfulPreparedPlan) {
  if (plan.kind !== "data") return undefined;
  const registration = registrationFor(plan.readContext.selection);
  if (registration) return registration.continuous ? registration : undefined;
  const read = defaultJavaAppendRead(plan);
  return read ? { continuous: javaAppendContinuousRead(read, plan.prepared.resultShape) } : undefined;
}

/** Read one owner selection through its registration plan, directly or with an already admitted registered path. */
export async function readPanelOwnerData(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  selection: PanelReadSelection,
  params: Record<string, unknown>,
  projection: RegisteredDataReadContext["projection"],
  path?: PanelReadPath,
): Promise<unknown> {
  const cache = new PanelReadBatchCache(owner, credentials);
  const context: RegisteredDataReadContext = {
    owner, credentials, selection, params, inputs: {}, projection, cache,
  };
  const declaration = selection.kind === "platform"
    ? platformObjectTypes[selection.typeId]?.reads?.[selection.method]
    : selection.kind === "interface"
      ? selection.method === "query" ? customerOntologyReads.query : undefined
      : customerOntologyReads[selection.method];
  const plan = await planOwnerDataRead(context, declaration, registrationFor(selection));
  const admittedPath = path ?? { source: { kind: "direct" as const } };
  const reads = plan.reads.map(item => ({ ...admittedPath, ...javaReadItem(item) }));
  const batch = await readViaJava(owner, reads, credentials);
  return plan.present(batch.results, { ...context, javaViewer: batch.viewer });
}
/** Read one or more panel members through the same admitted owner batch. */
export async function readPanelDataBatch(
  owner: ProductOwner, credentials: AssistantCredentials, reads: readonly ProductPanelReadRequest[],
  location?: RegisteredReadLocation,
): Promise<ProductPanelReadResponse[]> {
  const prepared = await prepareRegisteredDataReads(credentials, reads, { owner, ...(location && { location }) });
  return runPreparedDataReads(prepared);
}

export async function readPanelData(
  owner: ProductOwner, credentials: AssistantCredentials, request: ProductPanelReadRequest, location?: RegisteredReadLocation,
): Promise<ProductPanelReadResponse> {
  const [response] = await readPanelDataBatch(owner, credentials, [request], location);
  return response!;
}
