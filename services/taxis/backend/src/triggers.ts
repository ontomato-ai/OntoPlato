import { z } from "zod";
import type pg from "pg";
import { connect, decisionContract, finalDecision, principal, runSchema } from "./platform.js";
import { commands, requireThat, type Payload } from "./contracts.js";
import { observe } from "./coordination.js";
import type { Project } from "./project.js";

const name = z.string().min(1).max(128);
const route = principal
  .merge(decisionContract)
  .extend({
    projectId: z.string().uuid(),
    triggerId: name,
    triggerVersion: z.number().int().positive(),
    source: name,
    eventType: name,
    subject: name,
    evidenceKey: name,
  })
  .strict();
type Route = z.infer<typeof route>;
const history = z.object({ nextCursor: z.string().nullish(), runs: z.array(z.unknown()) });
const historyRecord = z.object({
  id: z.string().uuid(),
  taskId: name,
  trigger: z.string(),
  status: z.string(),
  snapshot: z.object({
    domainId: name,
    executorId: name,
    version: z.number(),
    targetKind: name,
    targetId: name.nullish(),
  }),
  executionDetails: z.object({ workflowRunId: z.string().uuid().optional() }).nullish(),
});
const eventSchema = z.object({
  specversion: z.literal("1.0"),
  id: z.string().uuid(),
  source: name,
  type: name,
  subject: name,
  data: z.object({
    projectId: z.string().uuid(),
    version: z.number().int().nonnegative(),
    occurredAt: z.string().datetime({ offset: true }),
    verdict: z.enum(["satisfied", "unsatisfied"]),
  }),
});

export async function consume(p: Project, data: Payload<"ConsumeTrigger">) {
  requireThat(p.identity.system, "SYSTEM_ONLY", 403);
  requireThat(!["terminated", "closed"].includes(p.row.status), "PROJECT_ENDED");
  const result = await observe(p, {
    evidenceKey: data.evidenceKey,
    sourceId: data.source,
    sourceVersion: data.sourceVersion,
    occurredAt: data.occurredAt,
    verdict: data.verdict,
  });
  await p.db.query(
    `INSERT INTO platform_event(project_id,trigger_id,event_source,event_id,event_type,subject,workflow_id,
    workflow_version,run_id,decision_id,evidence_id) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)`,
    [
      p.id,
      data.triggerId,
      data.source,
      data.eventId,
      data.eventType,
      data.subject,
      data.workflowId,
      data.workflowVersion,
      data.runId,
      data.decisionId,
      result.evidenceId,
    ],
  );
  return result;
}

type Deliver = (
  actor: string,
  project: string,
  commandId: string,
  payload: Payload<"ConsumeTrigger">,
) => Promise<void>;

// Read the authenticated Trigger history as the executor. A direct Praxis run
// with client-provided variables is insufficient to establish event provenance.
export class TriggerReader {
  private readonly routes: Route[];
  private next = 0;
  private cursors = new Map<Route, string>();
  constructor(
    private readonly pool: pg.Pool,
    config: string,
    private readonly deliver: Deliver,
  ) {
    this.routes = z.array(route).parse(JSON.parse(config || "[]"));
  }
  async due() {
    if (Date.now() < this.next) return;
    this.next = Date.now() + 15000;
    for (const binding of this.routes) {
      try {
        await this.page(binding);
      } catch {
        this.cursors.delete(binding);
        console.error("Taxis trigger history unavailable", binding.triggerId);
      }
    }
  }
  private async page(binding: Route) {
    const { request, user } = await connect(binding, binding.actor);
    const cursor = this.cursors.get(binding);
    const path =
      "/api/data-query/platform/triggers/" + encodeURIComponent(binding.triggerId) + "/runs?limit=50";
    const page = history.parse(await request(path + (cursor ? "&cursor=" + encodeURIComponent(cursor) : "")));
    for (const raw of page.runs) {
      const parsed = historyRecord.safeParse(raw);
      if (!parsed.success) continue;
      const record = parsed.data;
      const snapshot = record.snapshot;
      const runId = record.executionDetails?.workflowRunId;
      if (
        record.status !== "completed" ||
        !["http", "kafka", "rabbitmq", "activemq", "platform"].includes(record.trigger) ||
        !runId ||
        record.taskId !== binding.triggerId ||
        snapshot.domainId !== user.domainId ||
        snapshot.executorId !== user.id ||
        snapshot.version !== binding.triggerVersion ||
        snapshot.targetKind !== "workflow" ||
        snapshot.targetId !== binding.workflowId
      )
        continue;
      const seen = await this.pool.query("SELECT 1 FROM platform_event WHERE project_id=$1 AND run_id=$2", [
        binding.projectId,
        runId,
      ]);
      if (seen.rowCount) continue;
      try {
        const run = runSchema.parse(await request("/api/praxis/runs/" + runId));
        requireThat(
          run.id === runId &&
            run.triggerRef === "trigger:" + binding.triggerId &&
            run.triggerKey === binding.triggerId + ":" + record.id &&
            run.executor === user.loginCode,
          "WRONG_TRIGGER",
        );
        const event = eventSchema.parse(run.runtimeInputs.variables.event);
        if (
          event.id !== record.id ||
          event.source !== binding.source ||
          event.type !== binding.eventType ||
          event.subject !== binding.subject ||
          event.data.projectId !== binding.projectId
        )
          continue;
        const decision = finalDecision(run, binding);
        // Use the platform's execution ID for command deduplication. The event ID is supplied by the source.
        await this.deliver(
          user.id,
          binding.projectId,
          runId,
          commands.ConsumeTrigger.parse({
            runId,
            triggerId: binding.triggerId,
            workflowId: binding.workflowId,
            workflowVersion: binding.version,
            decisionId: decision.nodeInstanceId,
            eventId: event.id,
            eventType: event.type,
            source: event.source,
            subject: event.subject,
            evidenceKey: binding.evidenceKey,
            sourceVersion: event.data.version,
            occurredAt: event.data.occurredAt,
            verdict: event.data.verdict,
          }),
        );
      } catch {
        console.error("Taxis trigger result held for reconciliation", record.id);
      }
    }
    if (page.nextCursor) this.cursors.set(binding, page.nextCursor);
    else this.cursors.delete(binding);
  }
}
