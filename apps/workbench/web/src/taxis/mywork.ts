import { apiPost } from "@ontomato/platform-core/utils/api";

export type WorkBucket = "pending" | "tracking" | "handled";
export type WorkFamily = "assignment" | "review";
export type WorkKind =
  | "claim"
  | "deliver"
  | "rework"
  | "review"
  | "submitted"
  | "approved"
  | "returned"
  | "invalidated";
export type WorkRef = { projectId: string; family: WorkFamily; subjectId: string; round: number };
export type WorkCounts = Record<WorkBucket, number>;
export type WorkItem = {
  ref: WorkRef;
  bucket: WorkBucket;
  kind: WorkKind;
  projectRevision?: number;
  projectStatus?: string;
  projectTitle?: string;
  planWorkId?: string;
  title?: string;
  previousActorId?: string | null;
  nextActorId?: string | null;
  revisionNo?: number | null;
  openItems: string[];
  requiredItem?: string | null;
  dueAt?: string | null;
  eventAt?: string;
  availableActions: string[];
  detailRefs: Record<string, WorkDetailRef>;
  restrictions: string[];
};
export type WorkDetailRef = {
  kind?: "delivery" | "review" | string;
  projectId?: string;
  id?: string;
  purpose?: string;
  assignmentId?: string;
  round?: number;
};
export type MyWorkResponse = {
  complete: boolean;
  counts: WorkCounts | null;
  items: WorkItem[];
  nextCursor: string | null;
};

export type WorkFilter = {
  bucket: WorkBucket;
  kinds?: WorkKind[];
  projectId?: string;
  due?: "overdue" | "upcoming" | "none";
};

export function workKey(ref: WorkRef) {
  return [ref.projectId, ref.family, ref.subjectId, ref.round].join(":");
}

export async function listMyWork(
  body: WorkFilter & { cursor?: string; pageSize?: number },
  signal?: AbortSignal,
): Promise<MyWorkResponse> {
  return apiPost("/taxis/my-work", { op: "list", ...body }, { signal });
}

export async function resolveMyWork(ref: WorkRef, item?: string, signal?: AbortSignal): Promise<WorkItem> {
  return apiPost(
    "/taxis/my-work",
    { op: "resolve", ref, ...(item ? { item } : {}) },
    { signal },
  );
}

export const pendingKinds: WorkKind[] = ["claim", "deliver", "rework", "review"];
export const trackingKinds: WorkKind[] = ["submitted"];
export const handledKinds: WorkKind[] = ["approved", "returned", "submitted", "invalidated"];

export function kindsFor(bucket: WorkBucket) {
  if (bucket === "pending") return pendingKinds;
  if (bucket === "tracking") return trackingKinds;
  return handledKinds;
}
