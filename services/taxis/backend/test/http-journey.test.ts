import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { expect, it } from "vitest";
import pg from "pg";
import { migrate, domainNames, runtimePool } from "../src/database.js";
import { http } from "../src/http.js";

it("finishes a human workflow over HTTP with real isolated project and read boundaries", async () => {
  const domain = "http_" + randomUUID().replaceAll("-", "").slice(0, 12);
  const admin = new pg.Pool();
  const key = randomUUID();
  await migrate(domain, admin);
  const pool = runtimePool(domain);
  const server = http(pool, domain, key).listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const addr = server.address();
    if (!addr || typeof addr === "string") throw new Error("Listener did not start");
    const url = "http://127.0.0.1:" + addr.port + "/v1";
    let revision: number | undefined;
    let projectId: string | undefined;
    function headers(actor: string) {
      return {
        "x-taxis-domain": domain,
        "x-taxis-actor": actor,
        authorization: "Bearer " + key,
        "content-type": "application/json",
      };
    }
    async function query(actor: string, path: string, status = 200) {
      const res = await fetch(url + path, { headers: headers(actor) });
      expect(res.status).toBe(status);
      return (await res.json()) as Record<string, any>;
    }
    async function send(
      actor: string,
      commandName: string,
      payload: object,
      status = 200,
      commandId = randomUUID(),
    ) {
      const res = await fetch(url + "/commands", {
        method: "POST",
        headers: headers(actor),
        body: JSON.stringify({
          schemaVersion: 1,
          commandId,
          projectId,
          commandName,
          payload,
          expectedRevision: revision,
        }),
      });
      const body = (await res.json()) as Record<string, any>;
      expect(res.status, body.code).toBe(status);
      if (status === 200) {
        revision = body.revision;
        projectId = body.projectId;
      }
      return body;
    }
    const catalogue = await query("initiator", "/catalogue");
    expect(catalogue.commandSchemas.AcceptWork.properties.revisionId.format).toBe("uuid");
    await send("initiator", "CreateProject", {
      title: "Field review",
      projectKey: "case7",
      goal: { objective: "Publish a proposal" },
      members: [
        { role: "worker", actor: "a" },
        { role: "worker", actor: "b" },
        { role: "pm", actor: "pm" },
        { role: "coordinator", actor: "coord" },
        { role: "reviewer", actor: "other" },
        { role: "observer", actor: "reader" },
      ],
    });
    const path = "/projects/" + projectId + "/";
    async function detail(actor: string, kind: string, id: string, status = 200) {
      const result = await fetch(url + "/details", {
        method: "POST",
        headers: headers(actor),
        body: JSON.stringify({ projectId, kind, id }),
      });
      expect(result.status).toBe(status);
      return (await result.json()) as Record<string, unknown>;
    }
    async function chat(actor: string, body: object, status = 200) {
      const result = await fetch(url + "/conversations", {
        method: "POST",
        headers: headers(actor),
        body: JSON.stringify({ projectId, ...body }),
      });
      expect(result.status).toBe(status);
      return (await result.json()) as Record<string, any>;
    }
    const threadId = randomUUID();
    const turn = {
      id: randomUUID(),
      position: 1,
      revision,
      prompt: "Assign the field report",
      response: "Preview the plan",
      suggestion: { command: "SavePlanDraft" },
    };
    const message = { op: "append", threadId, turn };
    await chat("outsider", message, 403);
    await chat("a", { ...message, actor: "pm" }, 422);
    await chat("pm", message);
    await chat("pm", message);
    await chat("pm", { ...message, turn: { ...turn, prompt: "different" } }, 409);
    expect((await chat("a", { op: "history", threadId })).turns).toEqual([]);
    expect((await chat("initiator", { op: "list" })).threads).toEqual([]);
    expect((await chat("pm", { op: "list" })).threads).toMatchObject([{ id: threadId }]);
    expect((await chat("pm", { op: "history", threadId })).turns).toMatchObject([
      { ...turn, confirmed: false },
    ]);
    expect(catalogue.classList).not.toContain("conversation_turn");
    expect((await query("pm", path + "MyAssignments")).revision).toBe(revision);
    const competing = await Promise.all(
      [randomUUID(), randomUUID()].map(async (id) => {
        const response = await fetch(url + "/conversations", {
          method: "POST",
          headers: headers("pm"),
          body: JSON.stringify({ projectId, ...message, turn: { ...turn, id, position: 2 } }),
        });
        return response.status;
      }),
    );
    expect(competing.sort()).toEqual([200, 409]);
    expect((await chat("pm", { op: "history", threadId, before: 2 })).turns).toHaveLength(1);
    expect((await query("outsider", "/projects")).rows).toHaveLength(0);
    await query("outsider", path + "DecisionHistory", 403);
    const draft = await send(
      "pm",
      "SavePlanDraft",
      {
        plan: {
          tasks: [
            { key: "A", title: "Field report", assignee: "a", reviewer: "pm" },
            {
              key: "B",
              title: "Write",
              assignee: "b",
              reviewer: "pm",
              inputs: [{ from: "A", slot: "report" }],
            },
          ],
        },
      },
      200,
      turn.id,
    );
    expect((await chat("pm", { op: "history", threadId, before: 2 })).turns).toMatchObject([
      { id: turn.id, confirmed: true },
    ]);
    await chat("pm", { ...message, turn: { ...turn, id: randomUUID(), position: 3 } }, 409);
    const plan = await send("pm", "ProposePlan", {
      draftId: draft.draftId,
      draftRevision: draft.draftRevision,
    });
    await send("initiator", "ApprovePlan", { planId: plan.planId, contentDigest: plan.contentDigest });
    async function lifecycle(actor: string, body: object, status = 200) {
      const response = await fetch(url + "/project-context", {
        method: "POST",
        headers: headers(actor),
        body: JSON.stringify({ projectId, ...body }),
      });
      const value = (await response.json()) as Record<string, any>;
      expect(response.status, value.code).toBe(status);
      return value;
    }
    expect(
      await lifecycle("initiator", {
        op: "lifecycle",
        projectRevision: revision,
        intent: "pause_project",
        parameters: { reason: "Preview only" },
      }),
    ).toMatchObject({ ready: true, canConfirm: true, projectRevision: revision });
    expect(revision).toBeDefined();
    await lifecycle(
      "a",
      {
        op: "lifecycle",
        projectRevision: revision,
        intent: "pause_project",
        parameters: { reason: "Not the owner" },
      },
      403,
    );
    expect(await detail("pm", "plan", plan.planId)).toMatchObject({ verdict: "approved" });
    await detail("reader", "plan", plan.planId, 403);
    const [a] = (await query("a", path + "MyAssignments")).rows;
    const first = { assignmentId: a.id, round: a.round };
    await send("a", "AcknowledgeAssignment", first);
    await send("a", "StartWork", first);
    const issue = await send("a", "ReportBlocker", { ...first, reason: "No budget" });
    expect(await detail("coord", "issue", issue.issueId)).toMatchObject({ reason: "No budget" });
    await detail("b", "issue", issue.issueId, 403);
    await send("coord", "ResolveIssue", { issueId: issue.issueId, resolution: "Pending" }, 403);
    await send("initiator", "EscalateIssue", { issueId: issue.issueId, target: "coord", reason: "Check" });
    await send("coord", "ResolveIssue", { issueId: issue.issueId, resolution: "Budget approved" });
    expect(await detail("a", "issue", issue.issueId)).toMatchObject({ resolution: "Budget approved" });
    await send("a", "RecordFeedback", { ...first, message: "Done" });
    const v1 = await send("a", "SubmitDeliverable", { ...first, content: "First edit" });
    expect(await detail("a", "delivery", v1.revisionId)).toMatchObject({ content: "First edit" });
    expect(await detail("pm", "review", v1.revisionId)).not.toHaveProperty("content");
    await detail("pm", "delivery", v1.revisionId, 403);
    await detail("other", "review", v1.revisionId, 403);
    await detail("initiator", "delivery", v1.revisionId, 403);
    await send("pm", "RequestRework", { revisionId: v1.revisionId, reason: "Budget needed" });
    await detail("pm", "review", v1.revisionId, 409);
    expect(await detail("pm", "delivery", v1.revisionId)).toMatchObject({
      reason: "Budget needed",
      content: "First edit",
    });
    await detail("other", "delivery", v1.revisionId, 403);
    await detail("initiator", "delivery", v1.revisionId, 403);
    async function delivery(actor: string, ref: object, status = 200) {
      const response = await fetch(url + "/executors", {
        method: "POST",
        headers: headers(actor),
        body: JSON.stringify({ purpose: "delivery", projectId, ...ref }),
      });
      expect(response.status).toBe(status);
      return (await response.json()) as Record<string, unknown>;
    }
    await delivery("initiator", first, 403);
    await delivery("pm", first, 403);
    await delivery("a", { ...first, round: first.round + 1 }, 409);
    expect((await delivery("a", first)).outputs).toEqual([
      { item: "result", previous: "First edit", revision: 1, rework: "Budget needed" },
    ]);
    expect((await query("b", path + "MyAssignments")).rows).toHaveLength(0);
    const v2 = await send("a", "SubmitDeliverable", { ...first, content: "Updated budget" });
    await send("reader", "AcceptWork", { revisionId: v2.revisionId }, 403);
    const queue = await query("pm", path + "ReviewQueue");
    expect(queue.rows.map((row: { id: string }) => row.id)).toEqual([v2.revisionId]);
    await send("pm", "AcceptWork", { revisionId: v2.revisionId });
    expect(await detail("initiator", "delivery", v2.revisionId)).toMatchObject({
      content: "Updated budget",
      valid: true,
    });
    await detail("reader", "delivery", v2.revisionId, 403);
    const [b] = (await query("b", path + "MyAssignments")).rows;
    expect(b.inputs).toMatchObject([
      { slot: "report", content: "Updated budget", revisionId: v2.revisionId },
    ]);
    const second = { assignmentId: b.id, round: b.round };
    expect((await delivery("b", second)).inputs).toMatchObject([{ content: "Updated budget" }]);
    await send("b", "StartWork", second);
    expect((await delivery("b", second)).inputs).toMatchObject([
      { slot: "report", content: "Updated budget", revision_no: 2, title: "Field report" },
    ]);
    await delivery("a", first, 409);
    const proposal = await send("b", "SubmitDeliverable", {
      ...second,
      contentRef: "proposal",
      digest: "three",
    });
    await send("pm", "AcceptWork", { revisionId: proposal.revisionId });
    expect(await detail("initiator", "delivery", proposal.revisionId)).toMatchObject({
      content_ref: "proposal",
      digest: "three",
    });
    const evidence = await send("coord", "RecordObservation", {
      evidenceKey: "confirmation",
      sourceId: "Form 20",
      sourceVersion: 1,
      verdict: "satisfied",
      occurredAt: new Date().toISOString(),
    });
    for (const actor of ["initiator", "coord", "pm"]) {
      expect(await detail(actor, "evidence", evidence.evidenceId)).toEqual({
        id: evidence.evidenceId,
        source_id: "Form 20",
      });
    }
    for (const actor of ["reader", "a", "other"]) await detail(actor, "evidence", evidence.evidenceId, 403);
    await send("initiator", "CloseProject", {});
    expect(await detail("a", "delivery", v1.revisionId)).toMatchObject({ reason: "Budget needed" });
    expect((await query("reader", path + "GoalProgress")).status).toBe("closed");
  } finally {
    server.close();
    await pool.end();
    const { schema, runtime, reader } = domainNames(domain);
    await admin.query(`DROP SCHEMA "${schema}" CASCADE`);
    await admin.query(`DROP ROLE "${reader}", "${runtime}"`);
    await admin.end();
  }
});
