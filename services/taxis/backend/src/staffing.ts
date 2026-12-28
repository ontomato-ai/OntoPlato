import { requireThat, type CandidatePlan, type Payload, type Plan, type Task } from "./contracts.js";
import type { Project } from "./project.js";

export async function setProfile(p: Project, data: Payload<"SetMemberProfile">) {
  await p.authorize("owner");
  requireThat(
    await p.binding(data.actor, ["worker", "owner", "pm", "reviewer", "coordinator"]),
    "INVALID_MEMBER",
  );
  await p.db.query(
    `INSERT INTO member_profile(project_id,actor_id,skills,available,load_percent,capacity)
    VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(project_id,actor_id) DO UPDATE SET
    skills=excluded.skills,available=excluded.available,load_percent=excluded.load_percent,capacity=excluded.capacity`,
    [p.id, data.actor, [...new Set(data.skills)], data.available, data.loadPercent, data.capacity],
  );
  p.emit("ProfileChanged", { actor: data.actor });
  return { actor: data.actor };
}

type Member = {
  actor: string;
  roles: string[];
  skills: string[];
  available: boolean;
  loadPercent: number;
  capacity: number | null;
  assigned: number;
  automated: boolean;
};
export async function roster(p: Project) {
  const rows = await p.db.query<Member>(
    `WITH members AS (
    SELECT actor_id,array_agg(role ORDER BY role) AS roles FROM role_binding
    WHERE project_id=$1 AND revoked_at IS NULL AND (valid_until IS NULL OR valid_until>now())
    GROUP BY actor_id)
    SELECT m.actor_id AS actor,m.roles,coalesce(f.skills,'{}') AS skills,coalesce(f.available,true) AS available,
      coalesce(f.load_percent,0) AS "loadPercent",f.capacity,r.id IS NOT NULL AS automated,
      (SELECT count(*)::int FROM assignment a WHERE a.project_id=$1 AND a.actor_id=m.actor_id
        AND a.status NOT IN ('closed','revoked')) AS assigned
    FROM members m LEFT JOIN member_profile f ON f.project_id=$1 AND f.actor_id=m.actor_id
    LEFT JOIN runtime_binding r ON r.project_id=$1 AND r.actor_id=m.actor_id AND r.retired_at IS NULL AND r.assignment_id IS NULL
    ORDER BY m.actor_id`,
    [p.id],
  );
  return rows.rows;
}

export function qualified(member: Member | undefined, task: Pick<Task, "reviewer" | "requiredSkills">) {
  return (
    member &&
    member.actor !== task.reviewer &&
    member.roles.some((r) => ["worker", "pm", "owner"].includes(r)) &&
    (task.requiredSkills ?? []).every((skill) => member.skills.includes(skill))
  );
}
export function available(member: Member) {
  return (
    member.available &&
    member.loadPercent < 100 &&
    (member.capacity === null || member.assigned < member.capacity)
  );
}
export async function staff(p: Project, plan: CandidatePlan): Promise<Plan> {
  const members = await roster(p);
  const score = (m: Member) => m.loadPercent + (100 * m.assigned) / (m.capacity ?? 1);
  const tasks = plan.tasks.map((t) => {
    if (t.assignee) return { ...t, assignee: t.assignee };
    requireThat(t.requiredSkills?.length, "SKILLS_REQUIRED", 422, t.key);
    // A later dependent task can be planned for a busy specialist. Dispatch checks
    // live capacity again and holds it until a slot is free.
    const best = members
      .filter((m) => qualified(m, t) && m.available && m.loadPercent < 100)
      .sort((a, b) => Number(available(b)) - Number(available(a)) || score(a) - score(b))[0];
    requireThat(best, "NO_QUALIFIED_MEMBER", 422, t.key);
    best.assigned++;
    return { ...t, assignee: best.actor };
  });
  return { tasks, changes: plan.changes };
}
