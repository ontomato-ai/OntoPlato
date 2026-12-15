import type { DomainSubject, GrantRow, StepCandidatesResult } from "./types.js";

/**
 * Assignment: which concrete principal carries one human step, and who is allowed to decide it.
 *
 * Three things are deliberately kept apart here, because collapsing them is what makes an
 * "assign to the least-loaded person" policy impossible to swap:
 *
 *   - the assignment action (pin a step to a principal) — this file, once;
 *   - candidate resolution (workflow step -> subjects) — the platform's live answer, never cached;
 *   - the assignment policy (whom to pick) — not here. A Skill or policy decides, then names the principal.
 *
 * The one semantic that must not be a failure: a domain with no account directory answers with
 * `degraded: true`. That is not "nobody may decide" — it is "this edition has no role system",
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
  /** Candidates seen at resolution time. Empty when degraded or when the role has no members. */
  candidates: string[];
}

export interface RoleDirectory {
  subjects: DomainSubject[];
  /** Upper-cased role code -> the role ids that carry it in this domain. */
  roleIdsByCode: Map<string, Set<string>>;
  /** The deployment's sole subject, when its edition has no account directory. */
  singleSubject: string | null;
  /**
   * Explicit marker when the directory came from a step-scoped lookup where an empty candidate
   * list may still mean "the directory exists and this role has no members".
   */
  degraded?: boolean;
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

function resolvePrincipalSubject(
  principal: string,
  directory: RoleDirectory,
): DomainSubject | null {
  const trimmed = principal.trim();
  if (!trimmed) return null;
  const byId = directory.subjects.find((subject) => subject.id === trimmed);
  if (byId) return byId;
  const byLogin = directory.subjects.filter((subject) => samePrincipal(subject.loginCode, trimmed));
  return byLogin.length === 1 ? byLogin[0]! : null;
}

/** Normalize an explicit principal reference (user ID or loginCode) to the candidate's loginCode. */
export function canonicalizePrincipal(principal: string, directory: RoleDirectory): string {
  const matched = resolvePrincipalSubject(principal, directory);
  return matched ? matched.loginCode || matched.id : principal;
}

function isDegraded(directory: RoleDirectory): boolean {
  return directory.degraded !== undefined ? directory.degraded : directory.subjects.length === 0;
}

/** Build a RoleDirectory view from one live `/platform/governance/members` + `/workflow/grants` fetch. */
export function buildRoleDirectory(
  subjects: DomainSubject[],
  grants: GrantRow[],
  singleSubject: string | null,
): RoleDirectory {
  const roleIdsByCode = new Map<string, Set<string>>();
  for (const grant of grants) {
    const code = grant.roleCode?.trim().toUpperCase();
    const roleId = grant.roleId;
    if (!code || !roleId) continue;
    const set = roleIdsByCode.get(code) ?? new Set<string>();
    set.add(roleId);
    roleIdsByCode.set(code, set);
  }
  return {
    subjects,
    roleIdsByCode,
    singleSubject,
    degraded: subjects.length === 0,
  };
}

/** Build a step-scoped RoleDirectory view from one live `/internal/praxis/step-candidates` response. */
export function directoryFromStepCandidates(
  result: StepCandidatesResult,
  singleSubject: string | null,
): RoleDirectory {
  const roleKey = result.roleCode?.trim().toUpperCase();
  const syntheticRoleId = roleKey ? `step-role:${roleKey}` : null;
  const roleIdsByCode = new Map<string, Set<string>>();
  if (roleKey && syntheticRoleId) {
    roleIdsByCode.set(roleKey, new Set([syntheticRoleId]));
  }
  const subjects: DomainSubject[] = result.candidates.map((candidate) => ({
    id: candidate.id,
    loginCode: candidate.loginCode,
    displayName: candidate.displayName,
    roleIds: syntheticRoleId ? [syntheticRoleId] : [],
  }));
  return {
    subjects,
    roleIdsByCode,
    singleSubject,
    degraded: result.degraded,
  };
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
 * Resolve one human step's assignment when a run is created.
 *
 * Explicit picks are checked against the declared constraint; unpicked role steps stay unpinned
 * unless the deployment has no directory at all and names a single fallback subject.
 */
export function resolveAssignment(
  step: { id: string; assignee?: string | null },
  context: ResolveContext,
): Assignment {
  const declared = step.assignee ?? null;
  const expression = parseAssignee(declared);
  const { directory } = context;
  const degraded = isDegraded(directory);
  const candidates = degraded ? [] : candidatesFor(expression, directory);

  const explicit = context.assignments?.[step.id];
  if (explicit !== undefined) {
    const picked = parseAssignee(explicit);
    if (picked.kind !== "principal" && picked.kind !== "requester") {
      throw new AssignmentError(
        `Assignment for step ${step.id} must name a principal, got ${explicit}`,
      );
    }
    const target = picked.kind === "requester" ? context.requester : picked.value;
    if (expression.kind === "requester" && !samePrincipal(target, context.requester)) {
      throw new AssignmentError(
        `Principal ${target} is not eligible for step ${step.id} (belongs to requester ${context.requester})`,
      );
    }
    if (expression.kind === "principal") {
      const resolved = resolvePrincipalSubject(expression.value, directory);
      const matchesDeclared = resolved
        ? principalsOf(resolved).some((name) => samePrincipal(name, target))
        : samePrincipal(target, expression.value);
      if (!matchesDeclared) {
        throw new AssignmentError(
          `Principal ${target} is not eligible for step ${step.id} (belongs to ${expression.value})`,
        );
      }
      return {
        declared,
        assignedTo: resolved ? resolved.loginCode || resolved.id : target,
        source: "explicit",
        candidates,
      };
    }
    if ((expression.kind === "role" || expression.kind === "any") && !degraded) {
      const eligible = directory.subjects.some(
        (subject) =>
          candidates.some((name) => samePrincipal(name, subject.loginCode || subject.id)) &&
          principalsOf(subject).some((name) => samePrincipal(name, target)),
      );
      if (!eligible) {
        throw new AssignmentError(
          candidates.length > 0
            ? `Principal ${target} is not eligible for step ${step.id}; candidates are ${candidates.join(", ")}`
            : `Principal ${target} is not eligible for step ${step.id}; role has no members`,
        );
      }
    }
    return { declared, assignedTo: target, source: "explicit", candidates };
  }

  if (expression.kind === "requester") {
    return { declared, assignedTo: context.requester, source: "declared-principal", candidates };
  }
  if (expression.kind === "principal") {
    return { declared, assignedTo: expression.value, source: "declared-principal", candidates };
  }
  if (degraded && directory.singleSubject) {
    return {
      declared,
      assignedTo: directory.singleSubject,
      source: "single-subject",
      candidates: [],
    };
  }
  return { declared, assignedTo: null, source: "role-pool", candidates };
}

export interface EligibilitySubject {
  stepRef: string;
  assignee: string | null;
  assignedTo: string | null;
}

export interface EligibilityContext {
  requester: string;
  directory: RoleDirectory;
}

export interface Eligibility {
  ok: boolean;
  reason?: string;
  mode: "assigned" | "declared" | "directory" | "single-subject";
}

/**
 * Whether `assigner` needs an administrator override to change this step's pin.
 *
 * Claiming an unassigned pool, handing off one's own pin, or moving a pin as the run's requester
 * are ordinary acts; taking a step already pinned to someone else requires management authority.
 */
export function requiresReassignAuthority(
  step: { assignedTo: string | null; runRequester: string },
  assigner: string,
): boolean {
  if (!step.assignedTo) return false;
  if (samePrincipal(step.assignedTo, assigner)) return false;
  if (samePrincipal(step.runRequester, assigner)) return false;
  return true;
}

/**
 * Check whether `decider` may decide a human step.
 *
 * A concrete pin wins first: that is the assignment actually made. Only an unpinned step falls
 * back to the declared expression. And a degraded directory allows, because an edition with no
 * accounts cannot answer "does this person hold that role" — refusing there would block every
 * workflow instead of enforcing one.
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
    const resolved = resolvePrincipalSubject(expression.value, context.directory);
    const matchesDeclared = resolved
      ? principalsOf(resolved).some((name) => samePrincipal(name, decider))
      : samePrincipal(expression.value, decider);
    if (!matchesDeclared) {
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
  if (isDegraded(directory)) {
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
  const eligible = directory.subjects.some(
    (subject) =>
      candidates.some((name) => samePrincipal(name, subject.loginCode || subject.id)) &&
      principalsOf(subject).some((name) => samePrincipal(name, decider)),
  );
  if (!eligible) {
    return {
      ok: false,
      reason: `Only ${candidates.join(", ")} may decide step ${step.stepRef}`,
      mode: "directory",
    };
  }
  return { ok: true, mode: "directory" };
}

/** What a caller sees when it asks for a role's candidate set. */
export interface CandidateReport {
  roleCode: string | null;
  candidates: Array<{ principal: string; displayName: string; roleIds?: string[] }>;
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
    degraded: isDegraded(directory),
    fallback: directory.singleSubject,
  };
}

export function reportStepCandidates(
  result: StepCandidatesResult,
  singleSubject: string | null,
): CandidateReport {
  return {
    roleCode: result.roleCode,
    candidates: result.candidates.map((candidate) => ({
      principal: candidate.loginCode || candidate.id,
      displayName: candidate.displayName,
    })),
    degraded: result.degraded,
    fallback: singleSubject,
  };
}
