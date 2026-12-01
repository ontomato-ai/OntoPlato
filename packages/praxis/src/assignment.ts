import type { OntomatoProvider } from "./provider.js";
import type { DomainSubject } from "./types.js";

/**
 * Assignment: which concrete principal carries one human step, and who is allowed to decide it.
 *
 * Three things are deliberately kept apart here, because collapsing them is what makes an
 * "assign to the least-loaded person" policy impossible to swap:
 *
 *   - the assignment action (pin a step to a principal) — this file, once;
 *   - candidate resolution (role -> subjects) — the platform's governance data, proxied;
 *   - the assignment policy (whom to pick) — not here. A Skill decides, then names the principal.
 *
 * The one semantic that must not be a failure: a domain with no account directory answers with an
 * empty candidate list. That is not "nobody may decide" — it is "this edition has no role system",
 * so the step falls back to the single subject the deployment actually has.
 */
export class AssignmentError extends Error {}

export type AssignmentSource =
  /** Named by the caller when the run was created, or by a later assignment. */
  | "explicit"
  /** Pinned by the workflow definition itself (a `principal:` or `requester` expression). */
  | "declared-principal"
  /** A role pool: the candidate set is known, but no single person is picked. */
  | "role-pool"
  /** No directory at all; the step lands on the edition's sole subject. */
  | "single-subject";

export interface Assignment {
  /** The declared form (`role:DEPT_LEADER`). What the definition says, never a resolved person. */
  declared: string | null;
  /** A concrete principal when one is pinned; null means the step is a pool. */
  assignedTo: string | null;
  source: AssignmentSource;
  /** Candidates seen at resolution time. Empty means the domain published no directory. */
  candidates: string[];
}

export interface RoleDirectory {
  subjects: DomainSubject[];
  /** Upper-cased role code -> the role ids that carry it in this domain. */
  roleIdsByCode: Map<string, Set<string>>;
  /** The deployment's sole subject, when its edition has no account directory. */
  singleSubject: string | null;
}

export type AssigneeExpression =
  | { kind: "requester" }
  | { kind: "principal"; value: string }
  | { kind: "role"; value: string }
  | { kind: "any" };

/**
 * Read an assignee expression.
 *
 * An absent assignee means "no constraint declared", not "the requester": defaulting it to the
 * requester would silently forbid every other subject from an approval the definition never
 * restricted.
 */
export function parseAssignee(raw: string | null | undefined): AssigneeExpression {
  if (raw === null || raw === undefined || raw === "") return { kind: "any" };
  if (raw === "requester") return { kind: "requester" };
  if (raw.startsWith("principal:")) {
    const value = raw.slice("principal:".length);
    if (!value) throw new AssignmentError("An assignment names an empty principal");
    return { kind: "principal", value };
  }
  if (raw.startsWith("role:")) {
    const value = raw.slice("role:".length);
    if (!value || value === "any") return { kind: "any" };
    return { kind: "role", value };
  }
  // A bare value is a principal; workflows sometimes name an account directly.
  return { kind: "principal", value: raw };
}

/** Both `loginCode` and `id` address the same person, so a comparison must not depend on which. */
export function samePrincipal(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

function principalsOf(subject: DomainSubject): string[] {
  return [subject.loginCode, subject.id].filter((value): value is string => Boolean(value));
}

/**
 * The subjects that hold one role code.
 *
 * Codes are compared upper-cased: a workflow step and a role row are written by different people
 * at different times, and a case difference is not a permission decision.
 */
export function candidatesForRole(directory: RoleDirectory, roleCode: string): string[] {
  const roleIds = directory.roleIdsByCode.get(roleCode.trim().toUpperCase());
  if (!roleIds || roleIds.size === 0) return [];
  return directory.subjects
    .filter((subject) => subject.roleIds.some((id) => roleIds.has(id)))
    .map((subject) => subject.loginCode || subject.id)
    .filter(Boolean);
}

export function candidatesFor(
  expression: AssigneeExpression,
  directory: RoleDirectory,
): string[] {
  if (expression.kind === "role") return candidatesForRole(directory, expression.value);
  if (expression.kind === "any") {
    return directory.subjects.map((subject) => subject.loginCode || subject.id).filter(Boolean);
  }
  return [];
}

export interface ResolveContext {
  requester: string;
  /** Explicit picks from the request, keyed by template step id. */
  assignments?: Record<string, string> | undefined;
  directory: RoleDirectory;
}

/**
 * Decide which principal carries a step, and say why.
 *
 * An explicit pick is validated against the candidate set rather than trusted: an assignment that
 * names someone outside the role is exactly the case a decider check must later refuse, so it is
 * cheaper to refuse it at the point the wrong name was typed.
 */
export function resolveAssignment(
  step: { id: string; assignee?: string | null },
  context: ResolveContext,
): Assignment {
  const declared = step.assignee ?? null;
  const expression = parseAssignee(declared);
  const candidates = candidatesFor(expression, context.directory);

  const explicit = context.assignments?.[step.id];
  if (explicit !== undefined) {
    const picked = parseAssignee(explicit);
    if (picked.kind !== "principal") {
      throw new AssignmentError(
        `Assignment for step ${step.id} must name a principal (principal:<id> or a bare id), got "${explicit}"`,
      );
    }
    if (candidates.length > 0 && !candidates.some((name) => samePrincipal(name, picked.value))) {
      throw new AssignmentError(
        `Principal ${picked.value} is not eligible for step ${step.id} (${declared ?? "any"}); ` +
          `candidates are ${candidates.join(", ")}`,
      );
    }
    return { declared, assignedTo: picked.value, source: "explicit", candidates };
  }

  if (expression.kind === "principal") {
    return {
      declared,
      assignedTo: expression.value,
      source: "declared-principal",
      candidates,
    };
  }
  if (expression.kind === "requester") {
    return {
      declared,
      assignedTo: context.requester,
      source: "declared-principal",
      candidates: [context.requester],
    };
  }
  if (candidates.length > 0) {
    // A role step is a pool by default. Picking a member is the policy's job, not the engine's:
    // auto-selecting here would bake one policy in and make the other ones unreachable.
    return { declared, assignedTo: null, source: "role-pool", candidates };
  }
  if (context.directory.subjects.length > 0) {
    // A directory exists, so the constraint is real: this role simply has no members. That is a
    // pool nobody currently holds — an eligibility refusal, not a silent fallback onto whoever
    // happens to be around.
    return { declared, assignedTo: null, source: "role-pool", candidates: [] };
  }
  // No directory at all: there is no role system to satisfy, so the constraint is inapplicable
  // rather than unsatisfiable. Land on the one subject this edition has.
  return {
    declared,
    assignedTo: context.directory.singleSubject,
    source: "single-subject",
    candidates: [],
  };
}

export interface EligibilitySubject {
  stepRef: string;
  assignee: string | null;
  assignedTo: string | null;
}

/**
 * Whether changing this step's pin requires more than ordinary candidate eligibility.
 *
 * A role pool may be claimed by any eligible candidate. Once a step is pinned, a peer in the
 * same role is not thereby allowed to take it: only the current assignee, the run requester, or
 * an explicit reassignment administrator may move it.
 */
export function requiresReassignAuthority(
  step: { assignedTo: string | null; runRequester: string },
  assigner: string,
): boolean {
  if (!step.assignedTo) return false;
  return (
    !samePrincipal(step.assignedTo, assigner) &&
    !samePrincipal(step.runRequester, assigner)
  );
}

export interface EligibilityContext {
  requester: string;
  directory: RoleDirectory;
}

export interface Eligibility {
  ok: boolean;
  reason?: string;
  /**
   * How the answer was reached. Written to the decision record: "allowed because this domain
   * publishes no directory" and "allowed because this person holds the role" are the same verdict
   * but not the same evidence, and only one of them survives a migration to an edition with accounts.
   */
  mode: "assigned" | "declared" | "directory" | "single-subject";
}

/**
 * May this principal decide this step?
 *
 * Order matters. A pinned step is checked first: that is the assignment actually made. Only an
 * unpinned step falls back to the declared expression. And an empty directory allows, because an
 * edition with no accounts cannot answer "does this person hold that role" — refusing there would
 * block every workflow instead of enforcing one.
 */
export function assertEligible(
  step: EligibilitySubject,
  decider: string,
  context: EligibilityContext,
): Eligibility {
  if (step.assignedTo) {
    if (!samePrincipal(step.assignedTo, decider)) {
      return {
        ok: false,
        reason: `Step ${step.stepRef} is assigned to ${step.assignedTo}`,
        mode: "assigned",
      };
    }
    return { ok: true, mode: "assigned" };
  }

  const expression = parseAssignee(step.assignee);
  if (expression.kind === "principal") {
    if (!samePrincipal(expression.value, decider)) {
      return {
        ok: false,
        reason: `Step ${step.stepRef} belongs to ${expression.value}`,
        mode: "declared",
      };
    }
    return { ok: true, mode: "declared" };
  }
  if (expression.kind === "requester") {
    if (!samePrincipal(context.requester, decider)) {
      return {
        ok: false,
        reason: `Step ${step.stepRef} belongs to the requester`,
        mode: "declared",
      };
    }
    return { ok: true, mode: "declared" };
  }

  const { directory } = context;
  if (directory.subjects.length === 0) {
    // No directory in this edition: the role constraint has nothing to resolve against.
    return { ok: true, mode: "single-subject" };
  }

  const candidates = candidatesFor(expression, directory);
  if (candidates.length === 0) {
    return {
      ok: false,
      reason:
        expression.kind === "role"
          ? `Role ${expression.value} has no members published in this domain`
          : "No subject is published in this domain",
      mode: "directory",
    };
  }
  if (!candidates.some((name) => samePrincipal(name, decider))) {
    return {
      ok: false,
      reason: `Only ${candidates.join(", ")} may decide step ${step.stepRef}`,
      mode: "directory",
    };
  }
  return { ok: true, mode: "directory" };
}

/**
 * Loads the domain's subjects and its role-code mapping, cached briefly.
 *
 * Both are slow-changing governance facts read over HTTP; a per-request fan-out would make every
 * run creation cost two round trips it does not need, while caching them for a whole day would
 * make a newly granted approver invisible until a restart.
 */
export class RoleDirectoryLoader {
  private cached: { at: number; value: RoleDirectory } | null = null;

  constructor(
    private readonly provider: Pick<OntomatoProvider, "subjects" | "grants">,
    private readonly singleSubject: string | null,
    private readonly ttlMs = 5_000,
  ) {}

  async load(force = false): Promise<RoleDirectory> {
    if (!force && this.cached && Date.now() - this.cached.at < this.ttlMs) {
      return this.cached.value;
    }
    const [subjects, grants] = await Promise.all([
      this.provider.subjects(),
      this.provider.grants(),
    ]);
    const roleIdsByCode = new Map<string, Set<string>>();
    for (const grant of grants) {
      const code = grant.roleCode?.trim().toUpperCase();
      const roleId = grant.roleId;
      if (!code || !roleId) continue;
      const set = roleIdsByCode.get(code) ?? new Set<string>();
      set.add(roleId);
      roleIdsByCode.set(code, set);
    }
    const value: RoleDirectory = { subjects, roleIdsByCode, singleSubject: this.singleSubject };
    this.cached = { at: Date.now(), value };
    return value;
  }

  invalidate(): void {
    this.cached = null;
  }
}

/** What a caller sees when it asks for a role's candidate set. */
export interface CandidateReport {
  roleCode: string | null;
  candidates: Array<{ principal: string; displayName: string; roleIds: string[] }>;
  /**
   * True when the answer is "this edition has no directory", not "this role has no members".
   * The two look identical as an empty list and mean opposite things to a policy.
   */
  degraded: boolean;
  /** The principal an empty candidate set falls back to, when the deployment declares one. */
  fallback: string | null;
}

export function reportCandidates(
  directory: RoleDirectory,
  roleCode: string | null,
): CandidateReport {
  const expression: AssigneeExpression = roleCode
    ? { kind: "role", value: roleCode }
    : { kind: "any" };
  const names = candidatesFor(expression, directory);
  const byName = new Map(
    directory.subjects.map((subject) => [subject.loginCode || subject.id, subject]),
  );
  return {
    roleCode,
    candidates: names.map((name) => {
      const subject = byName.get(name);
      return {
        principal: name,
        displayName: subject?.displayName ?? name,
        roleIds: subject?.roleIds ?? [],
      };
    }),
    degraded: directory.subjects.length === 0,
    fallback: directory.singleSubject,
  };
}
