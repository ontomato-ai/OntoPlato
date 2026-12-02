import { describe, expect, it } from "vitest";
import {
  AssignmentError,
  assertEligible,
  buildRoleDirectory,
  candidatesForRole,
  directoryFromStepCandidates,
  parseAssignee,
  reportCandidates,
  reportStepCandidates,
  requiresReassignAuthority,
  resolveAssignment,
  type RoleDirectory,
} from "../src/assignment.js";
import type { DomainSubject, GrantRow } from "../src/types.js";

/** An enterprise-shaped domain: three accounts, two roles, one shared role code. */
const enterpriseDirectory = (): RoleDirectory => ({
  subjects: [
    { id: "u1", loginCode: "rnd1", displayName: "研发一号", roleIds: ["r-rnd"] },
    { id: "u2", loginCode: "dept_leader1", displayName: "部门领导", roleIds: ["r-leader"] },
    { id: "u3", loginCode: "dept_leader2", displayName: "部门领导二", roleIds: ["r-leader"] },
  ],
  roleIdsByCode: new Map([
    ["DEPT_LEADER", new Set(["r-leader"])],
    ["RND", new Set(["r-rnd"])],
  ]),
  singleSubject: null,
});

/** The open-source answer: no accounts at all, so no role can resolve. */
const openSourceDirectory = (singleSubject: string | null): RoleDirectory => ({
  subjects: [],
  roleIdsByCode: new Map(),
  singleSubject,
});

describe("parseAssignee", () => {
  it("reads each declared form", () => {
    expect(parseAssignee("requester")).toEqual({ kind: "requester" });
    expect(parseAssignee("principal:u1")).toEqual({ kind: "principal", value: "u1" });
    expect(parseAssignee("role:DEPT_LEADER")).toEqual({ kind: "role", value: "DEPT_LEADER" });
    expect(parseAssignee("dept_leader1")).toEqual({ kind: "principal", value: "dept_leader1" });
  });

  it("treats a missing or unconstrained assignee as a pool, not as the requester", () => {
    // Defaulting to the requester would forbid every other subject from an approval the
    // definition never restricted.
    expect(parseAssignee(null)).toEqual({ kind: "any" });
    expect(parseAssignee(undefined)).toEqual({ kind: "any" });
    expect(parseAssignee("role:any")).toEqual({ kind: "any" });
  });

  it("refuses an assignment that names nothing", () => {
    expect(() => parseAssignee("principal:")).toThrow(AssignmentError);
  });
});

describe("candidatesForRole", () => {
  it("resolves a role code to the subjects holding it", () => {
    expect(candidatesForRole(enterpriseDirectory(), "DEPT_LEADER").sort()).toEqual([
      "dept_leader1",
      "dept_leader2",
    ]);
  });

  it("does not let a case difference decide a permission", () => {
    expect(candidatesForRole(enterpriseDirectory(), "dept_leader")).toHaveLength(2);
  });

  it("returns nothing when the domain publishes no directory", () => {
    expect(candidatesForRole(openSourceDirectory("admin"), "DEPT_LEADER")).toEqual([]);
  });
});

describe("resolveAssignment", () => {
  it("pins an explicitly assigned principal", () => {
    const result = resolveAssignment(
      { id: "s2", assignee: "role:DEPT_LEADER" },
      {
        requester: "rnd1",
        assignments: { s2: "dept_leader1" },
        directory: enterpriseDirectory(),
      },
    );
    expect(result).toMatchObject({
      declared: "role:DEPT_LEADER",
      assignedTo: "dept_leader1",
      source: "explicit",
    });
    expect(result.candidates).toHaveLength(2);
  });

  it("refuses an assignment outside the role it claims", () => {
    expect(() =>
      resolveAssignment(
        { id: "s2", assignee: "role:DEPT_LEADER" },
        { requester: "rnd1", assignments: { s2: "rnd1" }, directory: enterpriseDirectory() },
      ),
    ).toThrow(/not eligible for step s2/);
  });

  it("refuses an assignment that names a role instead of a person", () => {
    expect(() =>
      resolveAssignment(
        { id: "s2", assignee: "role:DEPT_LEADER" },
        {
          requester: "rnd1",
          assignments: { s2: "role:DEPT_LEADER" },
          directory: enterpriseDirectory(),
        },
      ),
    ).toThrow(/must name a principal/);
  });

  it("leaves a role step unpinned, because picking a member is the policy's job", () => {
    // Auto-selecting the first candidate here would bake one policy into the engine and make
    // "least loaded" or "by subordination" unreachable without a code change.
    const result = resolveAssignment(
      { id: "s2", assignee: "role:DEPT_LEADER" },
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(result.assignedTo).toBeNull();
    expect(result.source).toBe("role-pool");
  });

  it("resolves the literal requester to a real principal", () => {
    const result = resolveAssignment(
      { id: "s3", assignee: "requester" },
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(result.assignedTo).toBe("rnd1");
    expect(result.source).toBe("declared-principal");
  });

  it("falls back to the sole subject only when no directory exists", () => {
    const degraded = resolveAssignment(
      { id: "s2", assignee: "role:DEPT_LEADER" },
      { requester: "admin", directory: openSourceDirectory("admin") },
    );
    expect(degraded).toMatchObject({ assignedTo: "admin", source: "single-subject" });

    // A directory that exists but where this role has no members is a different case entirely:
    // the constraint is real and unsatisfied, so the step stays unpinned.
    const noMembers = resolveAssignment(
      { id: "s2", assignee: "role:NOBODY" },
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(noMembers).toMatchObject({ assignedTo: null, source: "role-pool", candidates: [] });
  });
});

describe("assertEligible", () => {
  it("checks the pin before the declaration", () => {
    const context = { requester: "rnd1", directory: enterpriseDirectory() };
    expect(
      assertEligible(
        { stepRef: "s2", assignee: "role:DEPT_LEADER", assignedTo: "dept_leader2" },
        "dept_leader2",
        context,
      ).ok,
    ).toBe(true);
    // Pinned to one member, so the other member of the same role may not take it.
    expect(
      assertEligible(
        { stepRef: "s2", assignee: "role:DEPT_LEADER", assignedTo: "dept_leader2" },
        "dept_leader1",
        context,
      ),
    ).toMatchObject({ ok: false, mode: "assigned" });
  });

  it("admits any member of an unpinned role", () => {
    const check = assertEligible(
      { stepRef: "s2", assignee: "role:DEPT_LEADER", assignedTo: null },
      "dept_leader1",
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(check).toMatchObject({ ok: true, mode: "directory" });
  });

  it("refuses a principal holding none of the step's roles", () => {
    const check = assertEligible(
      { stepRef: "s2", assignee: "role:DEPT_LEADER", assignedTo: null },
      "rnd1",
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(check.ok).toBe(false);
    expect(check.reason).toMatch(/Only dept_leader1, dept_leader2 may decide/);
  });

  it("enforces separation of duty when the step belongs to the requester", () => {
    const check = assertEligible(
      { stepRef: "s2", assignee: "requester", assignedTo: null },
      "someone_else",
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(check.ok).toBe(false);
  });

  it("allows rather than blocks when the edition publishes no directory", () => {
    // Refusing here would stop every workflow on an open-source install instead of enforcing a
    // role that the edition does not have.
    const check = assertEligible(
      { stepRef: "s2", assignee: "role:DEPT_LEADER", assignedTo: null },
      "admin",
      { requester: "admin", directory: openSourceDirectory("admin") },
    );
    expect(check).toMatchObject({ ok: true, mode: "single-subject" });
  });

  it("refuses a role that has no members when a directory does exist", () => {
    const check = assertEligible(
      { stepRef: "s2", assignee: "role:FINANCE", assignedTo: null },
      "rnd1",
      { requester: "rnd1", directory: enterpriseDirectory() },
    );
    expect(check.ok).toBe(false);
    expect(check.reason).toMatch(/Role FINANCE has no members/);
  });

  it("compares principals case-insensitively without collapsing distinct names", () => {
    expect(
      assertEligible(
        { stepRef: "s2", assignee: "principal:Dept_Leader1", assignedTo: null },
        "dept_leader1",
        { requester: "rnd1", directory: enterpriseDirectory() },
      ).ok,
    ).toBe(true);
    expect(
      assertEligible(
        { stepRef: "s2", assignee: "principal:dept_leader1x", assignedTo: null },
        "dept_leader1",
        { requester: "rnd1", directory: enterpriseDirectory() },
      ).ok,
    ).toBe(false);
  });
});

describe("reportCandidates", () => {
  it("distinguishes an absent directory from a role with no members", () => {
    const degraded = reportCandidates(openSourceDirectory("admin"), "DEPT_LEADER");
    expect(degraded).toMatchObject({ degraded: true, fallback: "admin", candidates: [] });

    const empty = reportCandidates(enterpriseDirectory(), "FINANCE");
    expect(empty).toMatchObject({ degraded: false, fallback: null, candidates: [] });
  });

  it("names each candidate with the roles it holds", () => {
    const report = reportCandidates(enterpriseDirectory(), "DEPT_LEADER");
    expect(report.candidates.map((item) => item.principal).sort()).toEqual([
      "dept_leader1",
      "dept_leader2",
    ]);
    expect(report.candidates[0]?.roleIds).toEqual(["r-leader"]);
  });
});

describe("requiresReassignAuthority", () => {
  it("lets an eligible candidate claim an unassigned pool", () => {
    expect(
      requiresReassignAuthority(
        { assignedTo: null, runRequester: "requester" },
        "department-peer",
      ),
    ).toBe(false);
  });

  it("refuses a peer taking a step already pinned to somebody else", () => {
    expect(
      requiresReassignAuthority(
        { assignedTo: "dept_leader1", runRequester: "requester" },
        "dept_leader2",
      ),
    ).toBe(true);
  });

  it("lets the current assignee and the run requester move the pin", () => {
    const step = { assignedTo: "dept_leader1", runRequester: "requester" };
    expect(requiresReassignAuthority(step, "dept_leader1")).toBe(false);
    expect(requiresReassignAuthority(step, "requester")).toBe(false);
  });
});

describe("live directory and step candidates", () => {
  const subjects: DomainSubject[] = enterpriseDirectory().subjects;
  const grants: GrantRow[] = [
    { roleId: "r-leader", roleCode: "DEPT_LEADER" },
    { roleId: "r-leader-alt", roleCode: "dept_leader" },
    { roleId: null, roleCode: "BROKEN" },
  ];

  it("merges grants into one live role-code map without caching", () => {
    const built = buildRoleDirectory(subjects, grants, "admin");
    expect(built.roleIdsByCode.get("DEPT_LEADER")).toEqual(new Set(["r-leader", "r-leader-alt"]));
    expect(built.roleIdsByCode.has("BROKEN")).toBe(false);
    expect(built.singleSubject).toBe("admin");
  });

  it("distinguishes an empty role from a degraded directory on step candidates", () => {
    const emptyRole = directoryFromStepCandidates(
      {
        workflowId: "wf-1",
        version: 1,
        stepNo: 2,
        roleCode: "FINANCE",
        degraded: false,
        candidates: [],
      },
      "admin",
    );
    expect(
      assertEligible(
        { stepRef: "s2", assignee: "role:FINANCE", assignedTo: null },
        "rnd1",
        { requester: "rnd1", directory: emptyRole },
      ),
    ).toMatchObject({ ok: false, mode: "directory" });

    const degraded = directoryFromStepCandidates(
      {
        workflowId: "wf-1",
        version: 1,
        stepNo: 2,
        roleCode: "FINANCE",
        degraded: true,
        candidates: [],
      },
      "admin",
    );
    expect(
      assertEligible(
        { stepRef: "s2", assignee: "role:FINANCE", assignedTo: null },
        "admin",
        { requester: "admin", directory: degraded },
      ),
    ).toMatchObject({ ok: true, mode: "single-subject" });

    const report = reportStepCandidates(
      {
        workflowId: "wf-1",
        version: 1,
        stepNo: 2,
        roleCode: "DEPT_LEADER",
        degraded: false,
        candidates: [{ id: "u2", loginCode: "dept_leader1", displayName: "部门领导" }],
      },
      null,
    );
    expect(report).toEqual({
      roleCode: "DEPT_LEADER",
      candidates: [{ principal: "dept_leader1", displayName: "部门领导" }],
      degraded: false,
      fallback: null,
    });
  });
});
