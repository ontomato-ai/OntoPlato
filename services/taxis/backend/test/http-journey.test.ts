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
    async function send(actor: string, commandName: string, payload: object, status = 200) {
      const res = await fetch(url + "/commands", {
        method: "POST",
        headers: headers(actor),
        body: JSON.stringify({
          schemaVersion: 1,
          commandId: randomUUID(),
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
        { role: "observer", actor: "reader" },
      ],
    });
    const path = "/projects/" + projectId + "/";
    expect((await query("outsider", "/projects")).rows).toHaveLength(0);
    await query("outsider", path + "DecisionHistory", 403);
    const draft = await send("pm", "SavePlanDraft", {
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
    });
    const plan = await send("pm", "ProposePlan", {
      draftId: draft.draftId,
      draftRevision: draft.draftRevision,
    });
    await send("initiator", "ApprovePlan", { planId: plan.planId, contentDigest: plan.contentDigest });
    const [a] = (await query("a", path + "MyAssignments")).rows;
    const first = { assignmentId: a.id, round: a.round };
    await send("a", "AcknowledgeAssignment", first);
    await send("a", "StartWork", first);
    await send("a", "RecordFeedback", { ...first, message: "Done" });
    const v1 = await send("a", "SubmitDeliverable", { ...first, contentRef: "report/1", digest: "one" });
    await send("pm", "RequestRework", { revisionId: v1.revisionId, reason: "Budget needed" });
    expect((await query("b", path + "MyAssignments")).rows).toHaveLength(0);
    const v2 = await send("a", "SubmitDeliverable", { ...first, contentRef: "report/2", digest: "two" });
    await send("reader", "AcceptWork", { revisionId: v2.revisionId }, 403);
    const queue = await query("pm", path + "ReviewQueue");
    expect(queue.rows.map((row: { id: string }) => row.id)).toEqual([v2.revisionId]);
    await send("pm", "AcceptWork", { revisionId: v2.revisionId });
    const [b] = (await query("b", path + "MyAssignments")).rows;
    expect(b.inputs).toMatchObject([{ slot: "report", contentRef: "report/2", revisionId: v2.revisionId }]);
    const second = { assignmentId: b.id, round: b.round };
    await send("b", "StartWork", second);
    const proposal = await send("b", "SubmitDeliverable", {
      ...second,
      contentRef: "proposal",
      digest: "three",
    });
    await send("pm", "AcceptWork", { revisionId: proposal.revisionId });
    await send("initiator", "CloseProject", {});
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
