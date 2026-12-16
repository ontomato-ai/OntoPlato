import { computed, shallowRef } from "vue";
import { applicationCatalogSchema, navigationApplicationCatalogSchema, isPanelApplication, isPlatformCatalogApplication, type CatalogApplication } from "@ontomato/contracts/platform-identity";
import { isFrameConversationEntry, isNativeApplicationEntry } from "@ontomato/contracts/product-panels";
import { panelUsePath } from "@ontomato/contracts/panel-host";
import { ApiRequestError, nodeApiRequest } from "@ontomato/platform-core";

const applications = shallowRef<CatalogApplication[]>([]);
const details = shallowRef<ReadonlyMap<string, CatalogApplication>>(new Map());
const error = shallowRef<string | null>(null);
const loading = shallowRef(true);
const inFlightDetails = new Map<string, Promise<CatalogApplication>>();
const detailSeq = new Map<string, number>();
let inFlightCatalog: Promise<void> | null = null;
let catalogSeq = 0;
let generation = 0;

const mergedApplications = computed<CatalogApplication[]>(() => {
  const detailMap = details.value;
  if (detailMap.size === 0) return applications.value;
  const seen = new Set<string>();
  const merged = applications.value.map((app) => {
    seen.add(app.id);
    return detailMap.get(app.id) ?? app;
  });
  for (const [id, detail] of detailMap) {
    if (!seen.has(id)) merged.push(detail);
  }
  return merged;
});

export function resetApplicationCatalog(): void {
  generation += 1;
  catalogSeq = 0;
  detailSeq.clear();
  applications.value = [];
  details.value = new Map();
  inFlightDetails.clear();
  inFlightCatalog = null;
  error.value = null;
  loading.value = true;
}

export async function readApplicationCatalog(purpose = "navigation") {
  const response = await nodeApiRequest(`/api/data-query/platform/applications?purpose=${purpose}`, {});
  const body = await response.json();
  if (!body.success) throw new Error(body.message);
  return (purpose === "navigation" ? navigationApplicationCatalogSchema : applicationCatalogSchema).parse(body.data).filter(isPlatformCatalogApplication);
}

export async function readApplication(id: string): Promise<CatalogApplication> {
  const response = await nodeApiRequest(`/api/data-query/platform/applications/${encodeURIComponent(id)}`, {});
  const body = await response.json();
  if (!body.success) throw new Error(body.message);
  return applicationCatalogSchema.element.parse(body.data);
}

function storeDetail(app: CatalogApplication): void {
  if (!isPlatformCatalogApplication(app)) return;
  const next = new Map(details.value);
  next.set(app.id, app);
  details.value = next;
}

export function applicationById(id: string): CatalogApplication | null {
  return details.value.get(id) ?? applications.value.find((app) => app.id === id) ?? null;
}

export async function refreshApplication(id: string): Promise<CatalogApplication> {
  const epoch = generation;
  const seq = (detailSeq.get(id) ?? 0) + 1;
  detailSeq.set(id, seq);
  const task = readApplication(id).then((app) => {
    if (epoch === generation && detailSeq.get(id) === seq) storeDetail(app);
    return app;
  }).finally(() => {
    if (inFlightDetails.get(id) === task) inFlightDetails.delete(id);
  });
  inFlightDetails.set(id, task);
  return task;
}

export async function ensureApplication(id: string): Promise<CatalogApplication> {
  const existing = details.value.get(id);
  if (existing) return existing;
  const listed = applications.value.find((app) => app.id === id);
  if (listed?.panelUses !== undefined) return listed;
  const pending = inFlightDetails.get(id);
  if (pending) return pending;
  return refreshApplication(id);
}

function pruneDetails(visibleIds: ReadonlySet<string>): void {
  if (details.value.size === 0) return;
  let changed = false;
  const next = new Map<string, CatalogApplication>();
  for (const [id, app] of details.value) {
    if (visibleIds.has(id)) next.set(id, app);
    else changed = true;
  }
  if (changed) details.value = next;
}

function removeDetail(id: string): void {
  if (!details.value.has(id)) return;
  const next = new Map(details.value);
  next.delete(id);
  details.value = next;
}

async function refreshCatalog(options: { preserveOnError?: boolean } = {}): Promise<void> {
  const epoch = generation;
  const seq = ++catalogSeq;
  loading.value = true;
  const task = readApplicationCatalog().then(
    (next) => {
      if (epoch !== generation || seq !== catalogSeq) return;
      applications.value = next;
      pruneDetails(new Set(next.map((app) => app.id)));
      error.value = null;
    },
    (failure) => {
      if (epoch !== generation || seq !== catalogSeq) return;
      if (options.preserveOnError && applications.value.length > 0) {
        console.error(failure);
        return;
      }
      error.value = failure instanceof Error ? failure.message : String(failure);
    },
  ).finally(() => {
    if (epoch === generation && seq === catalogSeq) loading.value = false;
    if (inFlightCatalog === task) inFlightCatalog = null;
  });
  inFlightCatalog = task;
  return task;
}

/**
 * Re-reads the navigation catalog and every cached or in-flight application detail already requested
 * by the shell. Transient background failures preserve the previously loaded catalog instead of
 * blocking an active page.
 */
async function refreshLoaded(): Promise<void> {
  const loadedIds = new Set<string>([...details.value.keys(), ...inFlightDetails.keys()]);
  const tasks: Promise<unknown>[] = [];
  if (applications.value.length > 0 || inFlightCatalog !== null || !loading.value) {
    tasks.push(refreshCatalog({ preserveOnError: true }));
  }
  for (const id of loadedIds) {
    tasks.push(refreshApplication(id).catch((failure) => {
      if (failure instanceof ApiRequestError && (failure.status === 403 || failure.status === 404)) {
        removeDetail(id);
        return;
      }
      console.error(failure);
    }));
  }
  await Promise.all(tasks);
}

async function ensureCatalog(): Promise<void> {
  if (applications.value.length > 0 || !loading.value) return;
  if (inFlightCatalog) return inFlightCatalog;
  return refreshCatalog();
}

/**
 * The applications this reader may open, as the rail shows them. The list and the error are those of the last read that
 * finished: while the catalog is read again (after a publication, a rollback, another navigation) both stay, so the rail
 * never empties and fills up again, and the new list replaces the old one whole. A read that fails reports its error and
 * keeps the list there was.
 */
export function useApplicationCatalog() {
  return {
    applications,
    details,
    mergedApplications,
    error,
    loading,
    applicationById,
    ensureApplication,
    refreshApplication,
    ensureCatalog,
    refresh: refreshCatalog,
    refreshLoaded,
  };
}

export { firstVisiblePanelPath } from "./native-layouts";

/**
 * The native built-in application whose declared address space (`entry.path`) holds `path`, longest prefix winning.
 * Used to locate which single application to load on demand when navigation summaries omit `panelUses`.
 */
export function builtinApplicationForPath(path: string): CatalogApplication | null {
  let match: CatalogApplication | null = null;
  for (const app of mergedApplications.value) {
    if (app.kind !== "native" || isPanelApplication(app)) continue;
    const prefix = app.entry.path;
    if (path !== prefix && (app.id === "application-gallery" || !path.startsWith(`${prefix}/`))) continue;
    if (!match || prefix.length > match.entry.path.length) match = app;
  }
  return match;
}

/**
 * The built-in application that declares a panel entry at this address and lets this reader open it, from already-loaded
 * single-application details (or pre-populated catalog entries); null when none does or before that application is loaded.
 */
export function panelEntryApplication(path: string): string | null {
  return mergedApplications.value.find((app) => !isPanelApplication(app)
    && (app.panelUses ?? []).some((use) => !isNativeApplicationEntry(use) && panelUsePath(use.path) === path))?.id ?? null;
}

/** Whether a loaded application registers this address as its own conversation entry (`kind: "frame-conversation"`). */
export function isConversationEntryPath(path: string): boolean {
  return mergedApplications.value.some((app) =>
    (app.panelUses ?? []).some((use) => isFrameConversationEntry(use) && panelUsePath(use.path) === path));
}
