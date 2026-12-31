import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import type pg from "pg";
import { z } from "zod";
import { Refusal, requireThat, type Identity } from "./contracts.js";
import { transaction, type Db } from "./database.js";

export const workKinds = [
  "claim",
  "deliver",
  "rework",
  "review",
  "submitted",
  "approved",
  "returned",
  "invalidated",
] as const;
type WorkKind = (typeof workKinds)[number];
type Bucket = "pending" | "tracking" | "handled";
type Family = "assignment" | "review";
type Sort = { rank: number; due: string | null; event: string; key: string };

type WorkItem = {
  ref: { projectId: string; family: Family; subjectId: string; round: number };
  bucket: Bucket;
  kind: WorkKind;
  projectRevision: number;
  projectStatus: string;
  projectTitle: string;
  planWorkId: string | null;
  title: string;
  previousActorId: string | null;
  nextActorId: string | null;
  revisionNo: number | null;
  openItems: string[];
  requiredItem: string | null;
  dueAt: string | null;
  eventAt: string;
  availableActions: string[];
  detailRefs: Record<string, unknown>;
  restrictions: string[];
  _sort: Sort;
};

const uuid = z.string().uuid();
const refSchema = z
  .object({
    projectId: uuid,
    family: z.enum(["assignment", "review"]),
    subjectId: uuid,
    round: z.number().int().positive(),
  })
  .strict();
const listSchema = z
  .object({
    op: z.literal("list"),
    bucket: z.enum(["pending", "tracking", "handled"]),
    kinds: z.array(z.enum(workKinds)).min(1).max(workKinds.length).optional(),
    projectId: uuid.optional(),
    due: z.enum(["overdue", "upcoming", "none"]).optional(),
    cursor: z.string().min(1).max(4096).optional(),
    pageSize: z.number().int().min(1).max(100).default(30),
  })
  .strict();
const resolveSchema = z
  .object({
    op: z.literal("resolve"),
    ref: refSchema,
    item: z.string().trim().min(1).max(128).optional(),
  })
  .strict();

type AssignmentRow = {
  id: string;
  project_id: string;
  actor_id: string;
  round: number;
  status: string;
  issued_at: string;
  accept_by: string;
  due_at: string | null;
  project_title: string;
  project_revision: number;
  project_status: string;
  plan_work_id: string;
  plan_work_title: string;
  reviewer: string;
  spec: { outputs?: string[]; purpose?: string };
  role_valid: boolean;
  inputs_valid: boolean;
};
type RevisionRow = {
  id: string;
  assignment_id: string;
  item_key: string;
  revision_no: number;
  submitted_by: string;
  submitted_at: string;
  verdict: string | null;
  reason: string | null;
  decider: string | null;
  decided_at: string | null;
};
type ReviewRow = {
  revision_id: string;
  assignment_id: string;
  item_key: string;
  revision_no: number;
  submitted_by: string;
  submitted_at: string;
  round: number;
  due_at: string | null;
  project_id: string;
  project_title: string;
  project_revision: number;
  project_status: string;
  plan_work_id: string;
  plan_work_title: string;
  reviewer: string;
  role_valid: boolean;
  inputs_valid: boolean;
};
type HistoryRow = {
  revision_id: string;
  assignment_id: string;
  item_key: string;
  revision_no: number;
  submitted_by: string;
  submitted_at: string;
  assignment_status: string;
  round: number;
  project_id: string;
  project_title: string;
  project_revision: number;
  project_status: string;
  plan_work_id: string;
  plan_work_title: string;
  verdict: string | null;
  decider: string | null;
  decided_at: string | null;
  invalidated_by_id: string | null;
};
type DecisionRow = {
  decision_id: string;
  actor_id: string;
  verdict: string;
  decided_at: string;
  invalidated_by_id: string | null;
  revision_id: string;
  assignment_id: string;
  item_key: string;
  revision_no: number;
  submitted_by: string;
  round: number;
  project_id: string;
  project_title: string;
  project_revision: number;
  project_status: string;
  plan_work_id: string;
  plan_work_title: string;
};

const iso = (value: unknown): string | null => {
  if (value == null) return null;
  const date = value instanceof Date ? value : new Date(String(value));
  return Number.isFinite(date.getTime()) ? date.toISOString() : null;
};
const latest = (values: Array<string | null | undefined>) =>
  values
    .filter((value): value is string => Boolean(value))
    .sort((a, b) => (iso(b) ?? "").localeCompare(iso(a) ?? ""))[0] ?? new Date(0).toISOString();
const refKey = (ref: WorkItem["ref"]) =>
  [ref.projectId, ref.family, ref.subjectId, ref.round].join(":");
const outputs = (spec: AssignmentRow["spec"]) =>
  Array.isArray(spec.outputs) && spec.outputs.length ? spec.outputs.map(String) : ["result"];
const sort = (bucket: Bucket, dueAt: string | null, eventAt: string, key: string): Sort => {
  const now = Date.now();
  const overdue = dueAt != null && Date.parse(dueAt) < now;
  return {
    rank: bucket === "pending" ? (overdue ? 0 : dueAt ? 1 : 2) : bucket === "tracking" ? 3 : 4,
    due: dueAt,
    event: iso(eventAt) ?? new Date(0).toISOString(),
    key,
  };
};
function compareSort(left: Sort, right: Sort) {
  if (left.rank !== right.rank) return left.rank - right.rank;
  if (left.due || right.due) {
    if (!left.due) return 1;
    if (!right.due) return -1;
    const due = left.due.localeCompare(right.due);
    if (due) return due;
  }
  const event = right.event.localeCompare(left.event);
  return event || left.key.localeCompare(right.key);
}

async function assignmentRows(db: Db, actor: string, projectId?: string) {
  const result = await db.query<AssignmentRow>(
    `SELECT a.id,a.project_id,a.actor_id,a.round,a.status,a.issued_at,a.accept_by,a.due_at,
      p.title AS project_title,p.rev AS project_revision,p.status AS project_status,
      n.id AS plan_work_id,n.title AS plan_work_title,n.reviewer,c.spec,
      (r.revoked_at IS NULL AND (r.valid_until IS NULL OR r.valid_until>now())) AS role_valid,
      inputs_valid(a.id) AS inputs_valid
     FROM assignment a
     JOIN project p ON p.id=a.project_id AND p.active_plan_id IS NOT NULL
     JOIN plan_work n ON n.id=a.origin_plan_work_id AND n.work_id=a.work_id AND n.plan_version_id=p.active_plan_id
     JOIN work_contract c ON c.id=a.contract_id
     JOIN role_binding r ON r.id=a.role_binding_id
     WHERE a.actor_id=$1 AND ($2::uuid IS NULL OR a.project_id=$2::uuid)`,
    [actor, projectId ?? null],
  );
  return result.rows;
}

async function latestRevisions(db: Db, ids: string[]) {
  if (!ids.length) return new Map<string, RevisionRow>();
  const result = await db.query<RevisionRow>(
    `SELECT DISTINCT ON (d.assignment_id,d.item_key)
      d.id,d.assignment_id,d.item_key,d.revision_no,d.submitted_by,d.submitted_at,
      k.verdict,k.reason,k.actor_id AS decider,k.decided_at
     FROM deliverable_revision d
     LEFT JOIN acceptance ac ON ac.revision_id=d.id AND ac.invalidated_by_id IS NULL
     LEFT JOIN decision k ON k.id=ac.id
     WHERE d.assignment_id=ANY($1::uuid[])
     ORDER BY d.assignment_id,d.item_key,d.revision_no DESC`,
    [ids],
  );
  const map = new Map<string, RevisionRow>();
  for (const row of result.rows) map.set(row.assignment_id + ":" + row.item_key, row);
  return map;
}

function assignmentItem(row: AssignmentRow, revisions: Map<string, RevisionRow>): WorkItem | null {
  const expected = outputs(row.spec);
  const ref = {
    projectId: row.project_id,
    family: "assignment" as const,
    subjectId: row.id,
    round: Number(row.round),
  };
  const base = {
    ref,
    projectRevision: Number(row.project_revision),
    projectStatus: row.project_status,
    projectTitle: row.project_title,
    planWorkId: row.plan_work_id,
    title: row.plan_work_title,
    restrictions: [] as string[],
    detailRefs: {
      executor: { purpose: "delivery", projectId: row.project_id, assignmentId: row.id, round: Number(row.round) },
    },
  };
  const current = row.role_valid && row.inputs_valid;
  const history = expected
    .map((item) => revisions.get(row.id + ":" + item))
    .filter((revision): revision is RevisionRow => Boolean(revision));
  if (row.status === "issued") {
    if (!current || row.project_status !== "active") return null;
    const eventAt = iso(row.issued_at) ?? new Date(0).toISOString();
    const key = refKey(ref);
    return {
      ...base,
      bucket: "pending",
      kind: "claim",
      previousActorId: null,
      nextActorId: row.actor_id,
      revisionNo: history.length ? Math.max(...history.map((r) => Number(r.revision_no))) : null,
      openItems: expected,
      requiredItem: null,
      dueAt: iso(row.accept_by),
      eventAt,
      availableActions: ["AcknowledgeAssignment", "StartWork"],
      _sort: sort("pending", iso(row.accept_by), eventAt, key),
    };
  }
  if (["acknowledged", "in_progress"].includes(row.status)) {
    if (!current || row.project_status !== "active") return null;
    const openItems = expected.filter((item) => {
      const revision = revisions.get(row.id + ":" + item);
      return !revision || revision.verdict === "rework";
    });
    if (!openItems.length) return null;
    const returned = expected
      .map((item) => revisions.get(row.id + ":" + item))
      .filter((revision): revision is RevisionRow => revision?.verdict === "rework");
    const rework = returned.length > 0;
    const returnedLatest = returned
      .slice()
      .sort((a, b) => (iso(b.decided_at) ?? "").localeCompare(iso(a.decided_at) ?? ""))[0];
    const eventAt = rework
      ? latest(returned.flatMap((revision) => [revision.decided_at, revision.submitted_at]))
      : latest(history.flatMap((revision) => [revision.decided_at, revision.submitted_at]));
    const latestRevision = history
      .slice()
      .sort((a, b) => Number(b.revision_no) - Number(a.revision_no))[0];
    const actions = row.status === "acknowledged" ? ["StartWork", "SubmitDeliverable"] : ["SubmitDeliverable"];
    const key = refKey(ref);
    return {
      ...base,
      bucket: "pending",
      kind: rework ? "rework" : "deliver",
      previousActorId: rework ? returnedLatest!.decider : null,
      nextActorId: row.actor_id,
      revisionNo: rework
        ? Number(returnedLatest!.revision_no)
        : latestRevision
          ? Number(latestRevision.revision_no)
          : null,
      openItems,
      requiredItem: returnedLatest?.item_key ?? null,
      dueAt: iso(row.due_at),
      eventAt,
      availableActions: actions,
      detailRefs: {
        ...base.detailRefs,
        ...(latestRevision
          ? { delivery: { kind: "delivery", projectId: row.project_id, id: latestRevision.id } }
          : {}),
      },
      _sort: sort("pending", iso(row.due_at), eventAt, key),
    };
  }
  if (row.status === "submitted" && ["active", "paused"].includes(row.project_status)) {
    if (!current) return null;
    const submitted = history.slice().sort((a, b) => (iso(b.submitted_at) ?? "").localeCompare(iso(a.submitted_at) ?? ""))[0];
    const eventAt = submitted ? (iso(submitted.submitted_at) ?? iso(row.issued_at)!) : iso(row.issued_at)!;
    const key = refKey(ref);
    return {
      ...base,
      bucket: "tracking",
      kind: "submitted",
      previousActorId: row.actor_id,
      nextActorId: row.reviewer,
      revisionNo: submitted ? Number(submitted.revision_no) : null,
      openItems: [],
      requiredItem: null,
      dueAt: iso(row.due_at),
      eventAt,
      availableActions: [],
      detailRefs: {
        ...base.detailRefs,
        ...(submitted ? { delivery: { kind: "delivery", projectId: row.project_id, id: submitted.id } } : {}),
      },
      _sort: sort("tracking", iso(row.due_at), eventAt, key),
    };
  }
  return null;
}

async function pendingReviewRows(db: Db, actor: string, projectId?: string) {
  const result = await db.query<ReviewRow>(
    `SELECT d.id AS revision_id,d.assignment_id,d.item_key,d.revision_no,d.submitted_by,d.submitted_at,
      a.round,a.due_at,p.id AS project_id,p.title AS project_title,p.rev AS project_revision,p.status AS project_status,
      n.id AS plan_work_id,n.title AS plan_work_title,n.reviewer,
      (r.revoked_at IS NULL AND (r.valid_until IS NULL OR r.valid_until>now())) AS role_valid,
      inputs_valid(a.id) AS inputs_valid
     FROM deliverable_revision d
     JOIN assignment a ON a.id=d.assignment_id
     JOIN project p ON p.id=a.project_id AND p.active_plan_id IS NOT NULL
     JOIN plan_work n ON n.id=a.origin_plan_work_id AND n.plan_version_id=p.active_plan_id AND n.reviewer=$1
     JOIN role_binding r ON r.id=a.role_binding_id
     WHERE d.submitted_by<>$1 AND ($2::uuid IS NULL OR a.project_id=$2::uuid)
       AND a.status NOT IN ('revoked','closed') AND p.status='active'
       AND d.revision_no=(SELECT max(v.revision_no) FROM deliverable_revision v
         WHERE v.assignment_id=d.assignment_id AND v.item_key=d.item_key)
       AND NOT EXISTS (SELECT 1 FROM acceptance ac WHERE ac.revision_id=d.id)
       AND EXISTS (SELECT 1 FROM role_binding rb WHERE rb.project_id=a.project_id AND rb.actor_id=$1
         AND rb.role IN ('owner','pm','reviewer') AND rb.revoked_at IS NULL
         AND (rb.valid_until IS NULL OR rb.valid_until>now()))`,
    [actor, projectId ?? null],
  );
  return result.rows;
}

function reviewItem(row: ReviewRow): WorkItem | null {
  if (!row.role_valid || !row.inputs_valid) return null;
  const ref = {
    projectId: row.project_id,
    family: "review" as const,
    subjectId: row.revision_id,
    round: Number(row.round),
  };
  const eventAt = iso(row.submitted_at) ?? new Date(0).toISOString();
  return {
    ref,
    bucket: "pending",
    kind: "review",
    projectRevision: Number(row.project_revision),
    projectStatus: row.project_status,
    projectTitle: row.project_title,
    planWorkId: row.plan_work_id,
    title: row.plan_work_title,
    previousActorId: row.submitted_by,
    nextActorId: row.reviewer,
    revisionNo: Number(row.revision_no),
    openItems: [row.item_key],
    requiredItem: row.item_key,
    dueAt: null,
    eventAt,
    availableActions: ["AcceptWork", "RequestRework"],
    detailRefs: { review: { kind: "review", projectId: row.project_id, id: row.revision_id } },
    restrictions: [],
    _sort: sort("pending", null, eventAt, refKey(ref)),
  };
}

async function historySubmissions(db: Db, actor: string, projectId?: string) {
  const result = await db.query<HistoryRow>(
    `SELECT d.id AS revision_id,d.assignment_id,d.item_key,d.revision_no,d.submitted_by,d.submitted_at,
      a.status AS assignment_status,a.round,p.id AS project_id,p.title AS project_title,
      p.rev AS project_revision,p.status AS project_status,n.id AS plan_work_id,n.title AS plan_work_title,
      k.verdict,k.actor_id AS decider,k.decided_at,ac.invalidated_by_id
     FROM deliverable_revision d
     JOIN assignment a ON a.id=d.assignment_id
     JOIN project p ON p.id=a.project_id
     JOIN plan_work n ON n.id=a.origin_plan_work_id
     LEFT JOIN acceptance ac ON ac.revision_id=d.id
     LEFT JOIN decision k ON k.id=ac.id
     WHERE d.submitted_by=$1 AND ($2::uuid IS NULL OR a.project_id=$2::uuid)`,
    [actor, projectId ?? null],
  );
  return result.rows;
}

function historySubmissionItem(row: HistoryRow): WorkItem {
  const invalidated =
    row.invalidated_by_id != null || (row.verdict == null && row.assignment_status === "revoked");
  const kind: WorkKind = invalidated
    ? "invalidated"
    : row.verdict === "accepted"
      ? "approved"
      : row.verdict === "rework"
        ? "returned"
        : "submitted";
  const ref = {
    projectId: row.project_id,
    family: "assignment" as const,
    subjectId: row.assignment_id,
    round: Number(row.round),
  };
  const eventAt = iso(row.submitted_at) ?? new Date(0).toISOString();
  return {
    ref,
    bucket: "handled",
    kind,
    projectRevision: Number(row.project_revision),
    projectStatus: row.project_status,
    projectTitle: row.project_title,
    planWorkId: row.plan_work_id,
    title: row.plan_work_title,
    previousActorId: row.submitted_by,
    nextActorId: row.decider,
    revisionNo: Number(row.revision_no),
    openItems: [row.item_key],
    requiredItem: row.item_key,
    dueAt: null,
    eventAt,
    availableActions: [],
    detailRefs: { delivery: { kind: "delivery", projectId: row.project_id, id: row.revision_id } },
    restrictions: [],
    _sort: sort("handled", null, eventAt, row.revision_id),
  };
}

async function historyDecisions(db: Db, actor: string, projectId?: string) {
  const result = await db.query<DecisionRow>(
    `SELECT k.id AS decision_id,k.actor_id,k.verdict,k.decided_at,ac.invalidated_by_id,
      d.id AS revision_id,d.assignment_id,d.item_key,d.revision_no,d.submitted_by,a.round,
      p.id AS project_id,p.title AS project_title,p.rev AS project_revision,p.status AS project_status,
      n.id AS plan_work_id,n.title AS plan_work_title
     FROM decision k
     JOIN acceptance ac ON ac.id=k.id
     JOIN deliverable_revision d ON d.id=ac.revision_id
     JOIN assignment a ON a.id=d.assignment_id
     JOIN project p ON p.id=a.project_id
     JOIN plan_work n ON n.id=a.origin_plan_work_id
     WHERE k.kind='acceptance' AND k.actor_id=$1 AND ($2::uuid IS NULL OR a.project_id=$2::uuid)`,
    [actor, projectId ?? null],
  );
  return result.rows;
}

function historyDecisionItem(row: DecisionRow): WorkItem {
  const invalidated = row.invalidated_by_id != null;
  const kind: WorkKind = invalidated
    ? "invalidated"
    : row.verdict === "accepted"
      ? "approved"
      : "returned";
  const ref = {
    projectId: row.project_id,
    family: "review" as const,
    subjectId: row.revision_id,
    round: Number(row.round),
  };
  const eventAt = iso(row.decided_at) ?? new Date(0).toISOString();
  return {
    ref,
    bucket: "handled",
    kind,
    projectRevision: Number(row.project_revision),
    projectStatus: row.project_status,
    projectTitle: row.project_title,
    planWorkId: row.plan_work_id,
    title: row.plan_work_title,
    previousActorId: row.submitted_by,
    nextActorId: row.actor_id,
    revisionNo: Number(row.revision_no),
    openItems: [row.item_key],
    requiredItem: row.item_key,
    dueAt: null,
    eventAt,
    availableActions: [],
    detailRefs: { delivery: { kind: "delivery", projectId: row.project_id, id: row.revision_id } },
    restrictions: [],
    _sort: sort("handled", null, eventAt, row.decision_id),
  };
}

async function candidates(db: Db, actor: string, projectId?: string) {
  const assignments = await assignmentRows(db, actor, projectId);
  const revisions = await latestRevisions(
    db,
    assignments.map((row) => row.id),
  );
  const reviews = await pendingReviewRows(db, actor, projectId);
  const submissions = await historySubmissions(db, actor, projectId);
  const decisions = await historyDecisions(db, actor, projectId);
  const items: WorkItem[] = [];
  for (const row of assignments) {
    const item = assignmentItem(row, revisions);
    if (item) items.push(item);
  }
  for (const row of reviews) {
    const item = reviewItem(row);
    if (item) items.push(item);
  }
  for (const row of submissions) items.push(historySubmissionItem(row));
  for (const row of decisions) items.push(historyDecisionItem(row));
  const unique = new Map<string, WorkItem>();
  for (const item of items) {
    const key = item.bucket + ":" + refKey(item.ref) + ":" + item.kind;
    if (!unique.has(key)) unique.set(key, item);
  }
  return [...unique.values()];
}

function matches(item: WorkItem, filters: { projectId?: string; kinds?: WorkKind[]; due?: string }) {
  if (filters.projectId && item.ref.projectId !== filters.projectId) return false;
  if (filters.kinds?.length && !filters.kinds.includes(item.kind)) return false;
  if (filters.due) {
    if (item.bucket === "handled") return false;
    const due = item.dueAt ? Date.parse(item.dueAt) : null;
    if (filters.due === "overdue" && !(due != null && due < Date.now())) return false;
    if (filters.due === "upcoming" && !(due != null && due >= Date.now())) return false;
    if (filters.due === "none" && due != null) return false;
  }
  return true;
}

function signingKey(bridgeKey: string) {
  requireThat(bridgeKey && bridgeKey.length >= 32, "BRIDGE_AUTH_REQUIRED", 500);
  return bridgeKey;
}
function binding(identity: Identity, input: z.output<typeof listSchema>) {
  const normalized = [
    identity.domain,
    identity.actor,
    input.bucket,
    input.projectId ?? null,
    input.kinds ? [...input.kinds].sort() : null,
    input.due ?? null,
  ];
  return createHash("sha256").update(JSON.stringify(normalized)).digest("hex");
}
function encodeCursor(key: string, value: unknown) {
  const payload = Buffer.from(JSON.stringify(value)).toString("base64url");
  const signature = createHmac("sha256", key).update(payload).digest("base64url");
  return payload + "." + signature;
}
function decodeCursor(key: string, cursor: string) {
  const [payload, signature, extra] = cursor.split(".");
  requireThat(payload && signature && !extra, "INVALID_CURSOR", 409);
  const expected = createHmac("sha256", key).update(payload).digest();
  const actual = Buffer.from(signature, "base64url");
  requireThat(actual.length === expected.length && timingSafeEqual(actual, expected), "INVALID_CURSOR", 409);
  try {
    return JSON.parse(Buffer.from(payload, "base64url").toString("utf8")) as { b: string; k: Sort };
  } catch {
    throw new Refusal("INVALID_CURSOR", 409);
  }
}

async function list(pool: pg.Pool, identity: Identity, input: z.output<typeof listSchema>, bridgeKey: string) {
  return transaction(pool, async (db) => {
    await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    const all = (await candidates(db, identity.actor, input.projectId)).filter((item) => matches(item, input));
    const counts = { pending: 0, tracking: 0, handled: 0 };
    for (const item of all) counts[item.bucket] += 1;
    const sorted = all
      .filter((item) => item.bucket === input.bucket)
      .sort((left, right) => compareSort(left._sort, right._sort));
    const key = signingKey(bridgeKey);
    const expectedBinding = binding(identity, input);
    let start = 0;
    if (input.cursor) {
      const decoded = decodeCursor(key, input.cursor);
      requireThat(decoded.b === expectedBinding && decoded.k, "INVALID_CURSOR", 409);
      const boundary = decoded.k;
      start = sorted.findIndex((item) => compareSort(item._sort, boundary) > 0);
      if (start < 0) start = sorted.length;
    }
    const page = sorted.slice(start, start + input.pageSize);
    const last = page.at(-1);
    return {
      complete: true,
      counts,
      items: page,
      nextCursor:
        last && start + page.length < sorted.length ? encodeCursor(key, { b: expectedBinding, k: last._sort }) : null,
    };
  });
}

async function resolveAssignmentRef(db: Db, identity: Identity, input: z.output<typeof resolveSchema>) {
  const ref = input.ref;
  const result = await db.query<AssignmentRow & { submitted_by_actor: boolean; history_revision: string | null }>(
    `SELECT a.id,a.project_id,a.actor_id,a.round,a.status,a.issued_at,a.accept_by,a.due_at,
      p.title AS project_title,p.rev AS project_revision,p.status AS project_status,
      n.id AS plan_work_id,n.title AS plan_work_title,n.reviewer,c.spec,
      (r.revoked_at IS NULL AND (r.valid_until IS NULL OR r.valid_until>now())) AS role_valid,
      inputs_valid(a.id) AS inputs_valid,
      EXISTS (SELECT 1 FROM deliverable_revision h WHERE h.assignment_id=a.id AND h.submitted_by=$4) AS submitted_by_actor,
      (SELECT h.id FROM deliverable_revision h WHERE h.assignment_id=a.id AND h.submitted_by=$4
        ORDER BY h.submitted_at DESC,h.revision_no DESC LIMIT 1) AS history_revision
     FROM assignment a
     JOIN project p ON p.id=a.project_id
     JOIN plan_work n ON n.id=a.origin_plan_work_id
     JOIN work_contract c ON c.id=a.contract_id
     JOIN role_binding r ON r.id=a.role_binding_id
     WHERE a.id=$1 AND a.project_id=$2 AND a.round=$3`,
    [ref.subjectId, ref.projectId, ref.round, identity.actor],
  );
  const row = result.rows[0];
  requireThat(row, "FORBIDDEN", 403);
  requireThat(row.actor_id === identity.actor || row.submitted_by_actor, "FORBIDDEN", 403);
  const expected = outputs(row.spec);
  requireThat(!input.item || expected.includes(input.item), "INVALID_ITEM", 422);
  const revisions = await latestRevisions(db, [row.id]);
  const active = row.actor_id === identity.actor ? assignmentItem(row, revisions) : null;
  if (active) {
    const detail = active.detailRefs.delivery as { id?: string } | undefined;
    const latestRevision = expected
      .map((item) => revisions.get(row.id + ":" + item))
      .filter((revision): revision is RevisionRow => Boolean(revision))
      .sort((a, b) => Number(b.revision_no) - Number(a.revision_no))[0];
    return {
      ...active,
      detailRefs:
        latestRevision && !detail
          ? { ...active.detailRefs, delivery: { kind: "delivery", projectId: row.project_id, id: latestRevision.id } }
          : active.detailRefs,
      ...(input.item ? { requiredItem: input.item } : {}),
    };
  }
  requireThat(row.submitted_by_actor, "FORBIDDEN", 403);
  const history = await db.query<HistoryRow>(
    `SELECT d.id AS revision_id,d.assignment_id,d.item_key,d.revision_no,d.submitted_by,d.submitted_at,
      a.status AS assignment_status,a.round,p.id AS project_id,p.title AS project_title,
      p.rev AS project_revision,p.status AS project_status,n.id AS plan_work_id,n.title AS plan_work_title,
      k.verdict,k.actor_id AS decider,k.decided_at,ac.invalidated_by_id
     FROM deliverable_revision d
     JOIN assignment a ON a.id=d.assignment_id
     JOIN project p ON p.id=a.project_id
     JOIN plan_work n ON n.id=a.origin_plan_work_id
     LEFT JOIN acceptance ac ON ac.revision_id=d.id
     LEFT JOIN decision k ON k.id=ac.id
     WHERE d.id=$1 AND d.submitted_by=$2`,
    [row.history_revision, identity.actor],
  );
  const historical = history.rows[0] ? historySubmissionItem(history.rows[0]) : null;
  requireThat(historical, "FORBIDDEN", 403);
  return {
    ...historical,
    projectRevision: Number(row.project_revision),
    projectStatus: row.project_status,
    restrictions:
      row.actor_id === identity.actor
        ? ["RESPONSIBILITY_ENDED"]
        : row.role_valid && row.inputs_valid && row.project_status === "active"
          ? []
          : ["RESPONSIBILITY_ENDED"],
  };
}

async function resolveReviewRef(db: Db, identity: Identity, input: z.output<typeof resolveSchema>) {
  const ref = input.ref;
  const result = await db.query<
    ReviewRow & {
      assignment_status: string;
      role_exists: boolean;
      acceptance_id: string | null;
      verdict: string | null;
      decider: string | null;
      decided_at: string | null;
      invalidated_by_id: string | null;
      is_latest: boolean;
    }
  >(
    `SELECT d.id AS revision_id,d.assignment_id,d.item_key,d.revision_no,d.submitted_by,d.submitted_at,
      a.round,a.due_at,p.id AS project_id,p.title AS project_title,p.rev AS project_revision,p.status AS project_status,
      n.id AS plan_work_id,n.title AS plan_work_title,n.reviewer,a.status AS assignment_status,
      (r.revoked_at IS NULL AND (r.valid_until IS NULL OR r.valid_until>now())) AS role_valid,
      inputs_valid(a.id) AS inputs_valid,
      EXISTS (SELECT 1 FROM role_binding rb WHERE rb.project_id=a.project_id AND rb.actor_id=$3
        AND rb.role IN ('owner','pm','reviewer') AND rb.revoked_at IS NULL
        AND (rb.valid_until IS NULL OR rb.valid_until>now())) AS role_exists,
      ac.id AS acceptance_id,k.verdict,k.actor_id AS decider,k.decided_at,ac.invalidated_by_id,
      d.revision_no=(SELECT max(v.revision_no) FROM deliverable_revision v
        WHERE v.assignment_id=d.assignment_id AND v.item_key=d.item_key) AS is_latest
     FROM deliverable_revision d
     JOIN assignment a ON a.id=d.assignment_id
     JOIN project p ON p.id=a.project_id
     JOIN plan_work n ON n.id=a.origin_plan_work_id
     JOIN role_binding r ON r.id=a.role_binding_id
     LEFT JOIN acceptance ac ON ac.revision_id=d.id
     LEFT JOIN decision k ON k.id=ac.id
     WHERE d.id=$1 AND a.project_id=$2 AND a.round=$4`,
    [ref.subjectId, ref.projectId, identity.actor, ref.round],
  );
  const row = result.rows[0];
  requireThat(row && row.reviewer === identity.actor, "FORBIDDEN", 403);
  requireThat(!input.item || input.item === row.item_key, "INVALID_ITEM", 422);
  if (row.acceptance_id) {
    const invalidated = row.invalidated_by_id != null;
    const kind: WorkKind = invalidated ? "invalidated" : row.verdict === "accepted" ? "approved" : "returned";
    const eventAt = iso(row.decided_at) ?? iso(row.submitted_at) ?? new Date(0).toISOString();
    return {
      ref,
      bucket: "handled",
      kind,
      projectRevision: Number(row.project_revision),
      projectStatus: row.project_status,
      projectTitle: row.project_title,
      planWorkId: row.plan_work_id,
      title: row.plan_work_title,
      previousActorId: row.submitted_by,
      nextActorId: row.decider,
      revisionNo: Number(row.revision_no),
      openItems: [row.item_key],
      requiredItem: input.item ?? row.item_key,
      dueAt: null,
      eventAt,
      availableActions: [],
      detailRefs: { delivery: { kind: "delivery", projectId: row.project_id, id: row.revision_id } },
      restrictions: ["STALE_REVIEW"],
      _sort: sort("handled", null, eventAt, row.revision_id),
    };
  }
  const valid =
    row.role_valid &&
    row.inputs_valid &&
    row.role_exists &&
    row.project_status === "active" &&
    row.assignment_status !== "revoked" &&
    row.assignment_status !== "closed" &&
    row.is_latest;
  const eventAt = iso(row.submitted_at) ?? new Date(0).toISOString();
  return {
    ref,
    bucket: "pending",
    kind: "review",
    projectRevision: Number(row.project_revision),
    projectStatus: row.project_status,
    projectTitle: row.project_title,
    planWorkId: row.plan_work_id,
    title: row.plan_work_title,
    previousActorId: row.submitted_by,
    nextActorId: row.reviewer,
    revisionNo: Number(row.revision_no),
    openItems: [row.item_key],
    requiredItem: input.item ?? row.item_key,
    dueAt: null,
    eventAt,
    availableActions: valid ? ["AcceptWork", "RequestRework"] : [],
    detailRefs: { review: { kind: "review", projectId: row.project_id, id: row.revision_id } },
    restrictions: valid ? [] : [row.role_exists && row.role_valid ? "STALE_REVIEW" : "RESPONSIBILITY_ENDED"],
    _sort: sort("pending", null, eventAt, row.revision_id),
  };
}

export async function myWork(pool: pg.Pool, identity: Identity, input: unknown, bridgeKey: string) {
  const op = input && typeof input === "object" ? (input as { op?: unknown }).op : undefined;
  if (op === "list") return list(pool, identity, listSchema.parse(input), bridgeKey);
  if (op === "resolve") {
    const query = resolveSchema.parse(input);
    return transaction(pool, async (db) => {
      await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
      return query.ref.family === "assignment"
        ? resolveAssignmentRef(db, identity, query)
        : resolveReviewRef(db, identity, query);
    });
  }
  throw new Refusal("INVALID_PAYLOAD", 422);
}
