import "dotenv/config";
import crypto from "node:crypto";
import pg from "pg";

type Row = {
  id: string;
  domain_id: string;
  target_kind: string;
  target_id: string | null;
  app_id: string | null;
  form_revision: string | null;
  content: Record<string, unknown>;
  legacy_run_count: number;
};

const args = process.argv.slice(2);
const command = args.find((arg) => !arg.startsWith("--"));
if (command !== "check" && command !== "apply") {
  console.error("Usage: tsx scripts/migrate-triggers-event-ingress.ts check|apply [options]");
  console.error("Queue options: --mq-kind=kafka|rabbitmq|activemq --host=... --port=... --username=... --password=...");
  process.exit(2);
}
const option = (name: string) => args.find((arg) => arg.startsWith(`--${name}=`))?.slice(name.length + 3);
const domain = option("domain");
const mqKind = option("mq-kind");
const host = option("host");
const port = option("port");
const username = option("username");
const password = option("password");
if (mqKind && !["kafka", "rabbitmq", "activemq"].includes(mqKind)) {
  console.error(`Unsupported --mq-kind=${mqKind}`);
  process.exit(2);
}

const connectionString = process.env.WORKFLOW_DATABASE_URL
  ?? `postgresql://${process.env.POSTGRE_USER_NAME}:${encodeURIComponent(process.env.POSTGRE_PASSWORD ?? "")}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;
const client = new pg.Client({ connectionString });
await client.connect();
try {
  const rows = await client.query<Row>(
    `SELECT t.id,t.domain_id,t.target_kind,t.target_id,t.app_id,t.form_revision,t.content,
       (SELECT count(*)::int FROM trigger_run r WHERE r.task_id=t.id
          AND r.trigger IN ('queue','httpService','domainEvent','agentSignal')) AS legacy_run_count
       FROM trigger_def t
      WHERE ($1::text IS NULL OR t.domain_id=$1)
      ORDER BY t.domain_id,t.id`,
    [domain],
  );
  const blockers: string[] = [];
  const changes = rows.rows.flatMap((row) => {
    const source = record(row.content.source);
    if (!source) {
      try {
        return [{ row, ...canonicalLegacy(row) }];
      } catch (error) {
        blockers.push(`${row.id}: ${error instanceof Error ? error.message : String(error)}`);
        return [];
      }
    }
    if (source.kind === "schedule" || source.kind === "manual") return [];
    if (source.kind === "event") {
      const migrated = sanitizedEventSource(source);
      return JSON.stringify(migrated.source) !== JSON.stringify(source)
        || (migrated.secrets && Object.keys(migrated.secrets).length)
        || row.legacy_run_count > 0 ? [{
        row,
        source: migrated.source,
        secrets: migrated.secrets,
      }] : [];
    }
    if (source.kind === "queue" && !mqKind) {
      blockers.push(`${row.id}: queue trigger needs --mq-kind and broker connection options`);
      return [];
    }
    try {
      return [{ row, ...migratedSource(source, row.id) }];
    } catch (error) {
      blockers.push(`${row.id}: ${error instanceof Error ? error.message : String(error)}`);
      return [];
    }
  });
  console.log(JSON.stringify({
    command,
    domain,
    triggers: rows.rowCount,
    changes: changes.length,
    blockers,
  }, null, 2));
  if (command === "check" || blockers.length > 0 || changes.length === 0) {
    if (blockers.length > 0) process.exitCode = 1;
    process.exit();
  }

  await client.query("BEGIN");
  await client.query(`
    CREATE TABLE IF NOT EXISTS trigger_source_secret (
      task_id text PRIMARY KEY REFERENCES trigger_def(id) ON DELETE CASCADE,
      sealed_fields jsonb NOT NULL,
      updated_at timestamptz NOT NULL DEFAULT now()
    )`);
  for (const { row, source, secrets, content: replacement } of changes) {
    const content = replacement ? structuredClone(replacement) : structuredClone(row.content);
    content.source = source;
    await client.query("UPDATE trigger_def SET content=$2::jsonb,updated_at=now() WHERE id=$1",
      [row.id, JSON.stringify(content)]);
    if (secrets && Object.keys(secrets).length) {
      await client.query(`
        INSERT INTO trigger_source_secret(task_id,sealed_fields) VALUES($1,$2::jsonb)
        ON CONFLICT(task_id) DO UPDATE SET sealed_fields=EXCLUDED.sealed_fields,updated_at=now()
        `, [row.id, JSON.stringify(encryptSecrets(secrets))]);
    }
    const ingressKind = record(source.ingress)?.kind;
    if (source.kind === "event" && typeof ingressKind === "string")
      await client.query(
        `UPDATE trigger_run SET trigger=$2
          WHERE task_id=$1 AND trigger IN ('queue','httpService','domainEvent','agentSignal')`,
        [row.id, ingressKind],
      );
    const runs = await client.query<{ id: string; definition_snapshot: Record<string, unknown> }>(
      "SELECT id,definition_snapshot FROM trigger_run WHERE task_id=$1",
      [row.id],
    );
    for (const run of runs.rows) {
      const snapshot = structuredClone(run.definition_snapshot);
      const definition = record(snapshot.definition);
      if (!definition) continue;
      const oldDefinitionContent = record(definition.content);
      if (!oldDefinitionContent) continue;
      definition.content = replacement
        ? structuredClone(replacement)
        : { ...oldDefinitionContent, source };
      record(definition.content)!.source = source;
      rewriteEventPayload(definition.activation);
      await client.query("UPDATE trigger_run SET definition_snapshot=$2::jsonb WHERE id=$1",
        [run.id, JSON.stringify(snapshot)]);
    }
  }
  await client.query("COMMIT");
} catch (error) {
  await client.query("ROLLBACK").catch(() => undefined);
  throw error;
} finally {
  await client.end();
}

function canonicalLegacy(row: Row): {
  source: Record<string, unknown>;
  content: Record<string, unknown>;
  secrets?: Record<string, string>;
} {
  const mode = typeof row.content.mode === "string" ? row.content.mode : "schedule";
  const source = ["queue", "httpService", "domainEvent", "agentSignal"].includes(mode)
    ? migratedSource({
        kind: mode,
        ...(typeof row.content.queueName === "string" ? { queueName: row.content.queueName } : {}),
        ...(typeof row.content.orderingKey === "string" ? { orderingKey: row.content.orderingKey } : {}),
        ...(Number.isInteger(row.content.maxConcurrency)
          ? { maxConcurrency: row.content.maxConcurrency } : {}),
      }, row.id)
    : { source: { kind: mode } as Record<string, unknown> };
  const id = row.target_kind === "application" ? row.app_id : row.target_id;
  if (!id) throw new Error("legacy trigger has no target id");
  const activation: Record<string, unknown> = { kind: row.target_kind, id };
  if (row.target_kind === "application") {
    if (!row.form_revision) throw new Error("legacy application trigger has no form revision");
    activation.formRevision = row.form_revision;
  } else if (row.target_kind === "workflow") {
    activation.inputs = record(row.content.inputs) ?? {};
    if (record(row.content.variables)) activation.variables = record(row.content.variables);
    for (const key of ["requester", "goalText"]) {
      if (typeof row.content[key] === "string") activation[key] = row.content[key];
    }
  } else if (row.target_kind === "action") {
    activation.parameters = record(row.content.parameters) ?? {};
    if (Array.isArray(row.content.runStartParameters))
      activation.runStartParameters = row.content.runStartParameters;
  } else if (row.target_kind === "agentMailbox") {
    for (const key of ["instruction", "outputMode", "timeoutMs", "input", "executeAs", "onBehalfOf"]) {
      if (row.content[key] !== undefined) activation[key] = row.content[key];
    }
  }
  return {
    source: source.source,
    content: { source: source.source, activation },
    ...(source.secrets ? { secrets: source.secrets } : {}),
  };
}

function migratedSource(
  source: Record<string, unknown>,
  triggerId: string,
): { source: Record<string, unknown>; secrets?: Record<string, string> } {
  const oldKind = String(source.kind);
  const common = {
    ...(typeof source.orderingKey === "string" ? { orderingKey: source.orderingKey } : {}),
    ...(Number.isInteger(source.maxConcurrency) ? { maxConcurrency: source.maxConcurrency } : {}),
  };
  if (oldKind === "httpService")
    return { source: { kind: "event", ingress: { kind: "http" }, ...common } };
  if (oldKind === "domainEvent" || oldKind === "agentSignal")
    return { source: { kind: "event", ingress: { kind: "platform" }, ...common } };
  if (oldKind !== "queue") throw new Error(`unsupported source kind ${oldKind}`);
  if (!mqKind || !host) throw new Error("queue migration requires a broker host");
  if (mqKind === "kafka") {
    return secretSplit({
      kind: "event",
      ingress: {
        kind: "kafka",
        bootstrapServers: `${host}:${port ?? "9092"}`,
        topic: String(source.queueName ?? triggerId),
        consumerGroup: `ontomato-${triggerId}`,
        ...(username ? { username } : {}),
        ...(password ? { password } : {}),
        declareQueue: true,
      },
      ...common,
    });
  }
  if (mqKind === "rabbitmq") {
    return secretSplit({
      kind: "event",
      ingress: {
        kind: "rabbitmq",
        host,
        port: Number(port ?? 5672),
        vhost: "/",
        queue: String(source.queueName ?? triggerId),
        ...(username ? { username } : {}),
        ...(password ? { password } : {}),
      },
      ...common,
    });
  }
  return secretSplit({
    kind: "event",
    ingress: {
      kind: "activemq",
      brokerUrl: `tcp://${host}:${port ?? "61616"}`,
      queue: String(source.queueName ?? triggerId),
      ...(username ? { username } : {}),
      ...(password ? { password } : {}),
    },
    ...common,
  });
}

function sanitizedEventSource(
  source: Record<string, unknown>,
): { source: Record<string, unknown>; secrets?: Record<string, string> } {
  const ingress = record(source.ingress);
  if (!ingress) return { source };
  return secretSplit({
    ...source,
    ingress,
  });
}

function secretSplit(source: Record<string, unknown>): {
  source: Record<string, unknown>;
  secrets?: Record<string, string>;
} {
  const ingress = record(source.ingress);
  if (!ingress) return { source };
  const sanitized = structuredClone(source);
  const targetIngress = record(sanitized.ingress)!;
  if (targetIngress.kind === "rabbitmq" && targetIngress.declareQueue === undefined)
    targetIngress.declareQueue = true;
  const secrets: Record<string, string> = {};
  for (const field of ["password", "uri"]) {
    if (typeof targetIngress[field] !== "string" || targetIngress[field] === "") continue;
    secrets[field] = targetIngress[field] as string;
    delete targetIngress[field];
  }
  return {
    source: sanitized,
    ...(Object.keys(secrets).length ? { secrets } : {}),
  };
}

function encryptSecrets(secrets: Record<string, string>): Record<string, string> {
  const encodedKey = process.env.ONTOMATO_CONNECTION_SECRETS_KEY;
  if (!encodedKey) return secrets;
  const key = Buffer.from(encodedKey, "base64");
  if (![16, 24, 32].includes(key.length))
    throw new Error("ONTOMATO_CONNECTION_SECRETS_KEY must decode to 16, 24 or 32 bytes");
  const algorithm = key.length === 32 ? "aes-256-gcm" : key.length === 24 ? "aes-192-gcm" : "aes-128-gcm";
  return Object.fromEntries(Object.entries(secrets).map(([name, value]) => {
    const iv = crypto.randomBytes(12);
    const cipher = crypto.createCipheriv(algorithm, key, iv);
    const encrypted = Buffer.concat([cipher.update(value, "utf8"), cipher.final()]);
    const combined = Buffer.concat([iv, encrypted, cipher.getAuthTag()]);
    return [name, `enc:v1:${combined.toString("base64url")}`];
  }));
}

function rewriteEventPayload(activation: unknown): void {
  const target = record(activation);
  if (!target) return;
  const container = target.kind === "agentMailbox" ? record(target.input) : record(target.variables);
  const legacy = record(container?.event);
  if (!legacy) return;
  const id = typeof legacy.id === "string" ? legacy.id : crypto.randomUUID();
  const data = record(legacy.payload) ?? {};
  container!.event = {
    specversion: "1.0",
    id,
    source: "migrated-trigger",
    type: "legacy.event",
    datacontenttype: "application/json",
    data,
  };
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined;
}
