import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { expect, it } from "vitest";
import pg from "pg";
import { migrate, domainNames, runtimePool } from "../src/database.js";
import { http } from "../src/http.js";

async function fixture() {
  const domain = "work_" + randomUUID().replaceAll("-", "").slice(0, 12);
  const admin = new pg.Pool();
  const key = randomUUID();
  await migrate(domain, admin);
  const pool = runtimePool(domain);
  const server = http(pool, domain, key).listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Listener did not start");
  const url = "http://127.0.0.1:" + address.port + "/v1";
  const headers = (actor: string) => ({
    "x-taxis-domain": domain,
    "x-taxis-actor": actor,
    authorization: "Bearer " + key,
    "content-type": "application/json",
  });
  async function query(actor: string, path: string) {
    const response = await fetch(url + path, { headers: headers(actor) });
    const body = (await response.json()) as Record<string, any>;
    expect(response.status, body.code).toBe(200);
    return body;
  }
  async function send(
    actor: string,
    projectId: string | undefined,
    expectedRevision: number | undefined,
    commandName: string,
    payload: object,
    status = 200,
  ) {
    const response = await fetch(url + "/commands", {
      method: "POST",
      headers: headers(actor),
      body: JSON.stringify({
        schemaVersion: 1,
        commandId: randomUUID(),
        projectId,
        expectedRevision,
        commandName,
        payload,
      }),
    });
    const body = (await response.json()) as Record<string, any>;
    expect(response.status, body.code).toBe(status);
    return body;
  }
  async function work(actor: string, body: object, status = 200) {
    const response = await fetch(url + "/my-work", {
      method: "POST",
      headers: headers(actor),
      body: JSON.stringify(body),
    });
    const value = (await response.json()) as Record<string, any>;
    expect(response.status, value.code).toBe(status);
    return value;
  }
  async function close() {
    server.close();
    await pool.end();
    const names = domainNames(domain);
    await admin.query(`DROP SCHEMA "${names.schema}" CASCADE`);
    await admin.query(`DROP ROLE "${names.reader}", "${names.runtime}"`);
    await admin.end();
  }
  return { domain, pool, url, headers, query, send, work, close };
}

it("[workspace-journey] derives cross-project work and keeps downstream dispatch at zero until the second version is accepted", async () => {
  const fx = await fixture();
  try {
    const createdA = await fx.send("initiator", undefined, undefined, "CreateProject", {
      projectKey: "A",
      title: "澄明园区",
      goal: { objective: "完成用电分析并推动节能建议" },
      members: [
        { role: "worker", actor: "a" },
        { role: "worker", actor: "b" },
        { role: "reviewer", actor: "r" },
        { role: "pm", actor: "pm" },
      ],
    });
    const A = createdA.projectId as string;
    let revA = createdA.revision as number;
    const draftA = await fx.send("pm", A, revA, "SavePlanDraft", {
      plan: {
        tasks: [
          {
            key: "usage",
            title: "用电分析报告",
            assignee: "a",
            reviewer: "r",
            criteria: "按时段、用途、部门核对用电量，写明来源和缺口。",
          },
          {
            key: "advice",
            title: "节能建议",
            assignee: "b",
            reviewer: "r",
            inputs: [{ from: "usage", slot: "report", item: "result" }],
          },
        ],
      },
    });
    const proposedA = await fx.send("pm", A, draftA.revision, "ProposePlan", {
      draftId: draftA.draftId,
      draftRevision: draftA.draftRevision,
    });
    revA = (await fx.send("initiator", A, proposedA.revision, "ApprovePlan", {
      planId: proposedA.planId,
      contentDigest: proposedA.contentDigest,
    })).revision;

    const createdB = await fx.send("initiator", undefined, undefined, "CreateProject", {
      projectKey: "B",
      title: "二期园区",
      goal: { objective: "复核另一份用电分析" },
      members: [
        { role: "worker", actor: "b2" },
        { role: "reviewer", actor: "a" },
        { role: "pm", actor: "pm" },
      ],
    });
    const B = createdB.projectId as string;
    let revB = createdB.revision as number;
    const draftB = await fx.send("pm", B, revB, "SavePlanDraft", {
      plan: {
        tasks: [{ key: "usage", title: "用电分析报告", assignee: "b2", reviewer: "a" }],
      },
    });
    const proposedB = await fx.send("pm", B, draftB.revision, "ProposePlan", {
      draftId: draftB.draftId,
      draftRevision: draftB.draftRevision,
    });
    revB = (await fx.send("initiator", B, proposedB.revision, "ApprovePlan", {
      planId: proposedB.planId,
      contentDigest: proposedB.contentDigest,
    })).revision;
    const [b2Task] = (await fx.query("b2", `/projects/${B}/MyAssignments`)).rows;
    expect(stable(b2Task)).toEqual({ assignmentId: b2Task.id, round: b2Task.round });
    const b2Started = await fx.send("b2", B, revB, "StartWork", stable(b2Task));
    revB = b2Started.revision;
    const b2Submitted = await fx.send("b2", B, revB, "SubmitDeliverable", {
      ...stable(b2Task),
      content: "二期分时统计已完成，等待验收。",
    });
    revB = b2Submitted.revision;

    const pendingBefore = await fx.work("a", { op: "list", bucket: "pending", pageSize: 30 });
    expect(pendingBefore.complete).toBe(true);
    expect(pendingBefore.counts.pending).toBe(2);
    expect(pendingBefore.items).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ projectTitle: "澄明园区", title: "用电分析报告", kind: "claim" }),
        expect.objectContaining({ projectTitle: "二期园区", title: "用电分析报告", kind: "review" }),
      ]),
    );
    const [aTask] = (await fx.query("a", `/projects/${A}/MyAssignments`)).rows;
    expect(aTask.status).toBe("issued");
    const refA = {
      projectId: A,
      family: "assignment",
      subjectId: aTask.id,
      round: aTask.round,
    };
    const browsed = await fx.work("a", { op: "resolve", ref: refA });
    expect(browsed.availableActions).toEqual(["AcknowledgeAssignment", "StartWork"]);
    expect((await fx.query("a", `/projects/${A}/MyAssignments`)).rows[0].status).toBe("issued");

    const started = await fx.send("a", A, revA, "StartWork", stable(aTask));
    revA = started.revision;
    const v1 = await fx.send("a", A, revA, "SubmitDeliverable", {
      ...stable(aTask),
      content: "分时统计已完成，用途分类待核，缺部门映射。",
    });
    revA = v1.revision;
    const afterV1 = await fx.work("a", { op: "list", bucket: "pending" });
    expect(afterV1.counts.pending).toBe(1);
    expect(afterV1.items[0]).toMatchObject({ projectTitle: "二期园区", kind: "review" });
    const tracking = await fx.work("a", { op: "list", bucket: "tracking" });
    expect(tracking.counts.tracking).toBe(1);
    expect(tracking.items).toEqual([
      expect.objectContaining({ projectTitle: "澄明园区", kind: "submitted", nextActorId: "r" }),
    ]);
    const rReview = await fx.work("r", { op: "list", bucket: "pending" });
    expect(rReview.counts.pending).toBe(1);
    expect(rReview.items[0]).toMatchObject({ kind: "review", previousActorId: "a" });
    expect(rReview.items[0].ref).toMatchObject({ projectId: A, family: "review", subjectId: v1.revisionId });
    expect((await fx.query("b", `/projects/${A}/MyAssignments`)).rows).toHaveLength(0);

    const reviewRef = rReview.items[0].ref;
    const returned = await fx.send("r", A, revA, "RequestRework", {
      revisionId: v1.revisionId,
      reason: "空调电量误列为照明，请更正并附电表到部门的映射表",
    });
    revA = returned.revision;
    const afterReturn = await fx.work("a", { op: "list", bucket: "pending" });
    expect(afterReturn.counts.pending).toBe(2);
    const rework = afterReturn.items.find((item: any) => item.projectTitle === "澄明园区");
    expect(rework).toMatchObject({
      kind: "rework",
      previousActorId: "r",
      nextActorId: "a",
      revisionNo: 1,
      openItems: ["result"],
      availableActions: ["SubmitDeliverable"],
    });
    expect((await fx.work("r", { op: "resolve", ref: reviewRef })).availableActions).toEqual([]);
    expect((await fx.query("b", `/projects/${A}/MyAssignments`)).rows).toHaveLength(0);

    const v2 = await fx.send("a", A, revA, "SubmitDeliverable", {
      ...stable(aTask),
      content: "分时统计已完成，已更正空调分类，并附电表到部门映射来源。",
    });
    revA = v2.revision;
    expect((await fx.work("a", { op: "list", bucket: "pending" })).counts.pending).toBe(1);
    expect((await fx.work("r", { op: "list", bucket: "pending" })).counts.pending).toBe(1);

    const competing = await Promise.all(
      [randomUUID(), randomUUID()].map(async (commandId) => {
        const response = await fetch(fx.url + "/commands", {
          method: "POST",
          headers: fx.headers("r"),
          body: JSON.stringify({
            schemaVersion: 1,
            commandId,
            projectId: A,
            commandName: "AcceptWork",
            payload: { revisionId: v2.revisionId, purpose: "internal", reason: "符合标准" },
            expectedRevision: revA,
          }),
        });
        return response.status;
      }),
    );
    expect(competing.sort()).toEqual([200, 409]);
    expect((await fx.work("r", { op: "list", bucket: "pending" })).counts.pending).toBe(0);
    expect((await fx.work("a", { op: "list", bucket: "pending" })).counts.pending).toBe(1);
    const downstream = await fx.query("b", `/projects/${A}/MyAssignments`);
    expect(downstream.rows).toHaveLength(1);
    expect(downstream.rows[0].inputs).toMatchObject([{ slot: "report", revisionId: v2.revisionId }]);
    const evidence = await fx.pool.query(
      `SELECT
        (SELECT count(*)::int FROM acceptance WHERE revision_id=$1 AND invalidated_by_id IS NULL) AS accepted,
        (SELECT count(*)::int FROM assignment WHERE work_id=(SELECT work_id FROM deliverable_revision WHERE id=$1)
          AND status NOT IN ('revoked','closed')) AS live_upstream,
        (SELECT count(*)::int FROM input_binding WHERE revision_id=$1) AS bound_downstream`,
      [v2.revisionId],
    );
    expect(evidence.rows[0]).toEqual({ accepted: 1, live_upstream: 0, bound_downstream: 1 });
    expect((await fx.query("b", `/projects/${A}/MyAssignments`)).rows[0].inputs[0].revisionId).toBe(
      v2.revisionId,
    );
  } finally {
    await fx.close();
  }
});

it("[workspace-boundary] paginates stable work, rejects foreign references and removes expired responsibility", async () => {
  const fx = await fixture();
  try {
    const created = await fx.send("initiator", undefined, undefined, "CreateProject", {
      projectKey: "P",
      title: "分页项目",
      goal: { objective: "验证稳定分页与过期职责" },
      members: [
        { role: "worker", actor: "a" },
        { role: "worker", actor: "other" },
        { role: "reviewer", actor: "r" },
        { role: "pm", actor: "pm" },
      ],
    });
    const P = created.projectId as string;
    let revision = created.revision as number;
    const draft = await fx.send("pm", P, revision, "SavePlanDraft", {
      plan: {
        tasks: ["one", "two", "three"].map((key) => ({
          key,
          title: "同名工作 " + key,
          assignee: "a",
          reviewer: "r",
          outputs: key === "two" ? ["summary", "report"] : ["result"],
        })),
      },
    });
    const proposed = await fx.send("pm", P, draft.revision, "ProposePlan", {
      draftId: draft.draftId,
      draftRevision: draft.draftRevision,
    });
    revision = (await fx.send("initiator", P, proposed.revision, "ApprovePlan", {
      planId: proposed.planId,
      contentDigest: proposed.contentDigest,
    })).revision;
    const first = await fx.work("a", { op: "list", bucket: "pending", pageSize: 2 });
    expect(first.complete).toBe(true);
    expect(first.counts.pending).toBe(3);
    expect(first.items).toHaveLength(2);
    expect(first.nextCursor).toEqual(expect.any(String));
    const second = await fx.work("a", {
      op: "list",
      bucket: "pending",
      pageSize: 2,
      cursor: first.nextCursor,
    });
    expect(second.counts.pending).toBe(3);
    expect(second.items).toHaveLength(1);
    expect(second.nextCursor).toBeNull();
    const all = [...first.items, ...second.items].map((item: any) => item.ref.subjectId);
    expect(new Set(all).size).toBe(3);
    expect((await fx.work("a", {
      op: "list",
      bucket: "pending",
      kinds: ["claim"],
      cursor: first.nextCursor,
    }, 409)).code).toBe("INVALID_CURSOR");

    const foreign = await fx.work("a", {
      op: "resolve",
      ref: { ...first.items[0].ref, projectId: randomUUID() },
    }, 403);
    expect(foreign.code).toBe("FORBIDDEN");
    expect((await fx.work("other", { op: "resolve", ref: first.items[0].ref }, 403)).code).toBe("FORBIDDEN");
    expect((await fx.work("a", {
      op: "resolve",
      ref: first.items[0].ref,
      item: "not-an-output",
    }, 422)).code).toBe("INVALID_ITEM");

    const assignments = (await fx.query("a", `/projects/${P}/MyAssignments`)).rows;
    const two = assignments.find((row: any) => row.outputs.includes("summary") && row.outputs.includes("report"));
    revision = (await fx.send("a", P, revision, "StartWork", stable(two))).revision;
    const output1 = await fx.send("a", P, revision, "SubmitDeliverable", {
      ...stable(two),
      item: "summary",
      content: "摘要已提交",
    });
    revision = output1.revision;
    const output2 = await fx.send("a", P, revision, "SubmitDeliverable", {
      ...stable(two),
      item: "report",
      content: "报告第一版",
    });
    revision = output2.revision;
    const rPending = await fx.work("r", { op: "list", bucket: "pending" });
    expect(rPending.counts.pending).toBe(2);
    const report = rPending.items.find((item: any) => item.requiredItem === "report");
    revision = (await fx.send("r", P, revision, "RequestRework", {
      revisionId: report.ref.subjectId,
      reason: "补齐映射",
    })).revision;
    const mixed = await fx.work("a", { op: "list", bucket: "pending", projectId: P });
    const returned = mixed.items.find((item: any) => item.kind === "rework");
    expect(returned).toMatchObject({ openItems: ["report"], requiredItem: "report" });
    const oldAction = await fx.work("a", { op: "resolve", ref: returned.ref, item: "report" });
    expect(oldAction.availableActions).toEqual(["SubmitDeliverable"]);

    await fx.pool.query(
      `UPDATE role_binding SET valid_until=now()-interval '1 second'
       WHERE project_id=$1 AND actor_id='a' AND role='worker' AND revoked_at IS NULL`,
      [P],
    );
    const expired = await fx.work("a", { op: "list", bucket: "pending", projectId: P });
    expect(expired.items).toEqual([]);
    expect(expired.counts.pending).toBe(0);
  } finally {
    await fx.close();
  }
});

function stable(row: Record<string, any>) {
  return { assignmentId: row.id, round: row.round };
}
