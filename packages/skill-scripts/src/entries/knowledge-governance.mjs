import { readFile, writeFile, mkdir, rm } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { resolveConnection } from "../shared/connection.mjs";

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const actions = {
  "read-input":"read_input",
  "import-knowledge":"import_knowledge",
  "import-pending":"import_knowledge",
  "read-knowledge": "read_knowledge",
  "read-ontology": "read_ontology",
  "search-history": "search_history",
  "read-history": "read_history",
  "read-evidence": "read_evidence",
  "collect-turn-artifacts": "collect_turn_artifacts",
  "read-work-record": "read_work_record",
  "update-work-record": "update_work_record",
};

async function main() {
  const [command, arg] = process.argv.slice(2);
  if (!["begin", "close", ...Object.keys(actions)].includes(command))
    throw new Error("Unknown governance command; see SKILL.md");
  const args = arg
    ? JSON.parse(arg.startsWith("@") ? await readFile(arg.slice(1), "utf8") : arg)
    : {};
  const effectiveEnv = process.env.ONTOMATO_GOVERNANCE_TK
    ? { ...process.env, ONTOMATO_TK: process.env.ONTOMATO_GOVERNANCE_TK, ONTOMATO_API_KEY: "" }
    : process.env;
  const governanceConn = await resolveConnection("governance", {
    env: effectiveEnv,
    cwd: process.cwd(),
    skillDir,
    requireAuth: false,
  });
  const platform = governanceConn.mode === "callback";
  const ontologyConn = platform
    ? await resolveConnection("ontology", {
        env: effectiveEnv,
        cwd: process.cwd(),
        skillDir,
        requireAuth: false,
      })
    : null;
  const stateFile = platform ? "work/.governance-platform-window.json" : "work/.governance-run.json";
  const correlationId = governanceConn.headers["X-Correlation-Id"] ?? randomUUID();
  const governanceHeaders = {
    "content-type": "application/json",
    ...governanceConn.headers,
    "X-Correlation-Id": correlationId,
  };
  const ontologyHeaders = platform
    ? {
        "content-type": "application/json",
        ...ontologyConn.headers,
        "X-Correlation-Id": correlationId,
      }
    : governanceHeaders;

  let state = null;
  async function call(route, body, extra = {}) {
    const baseUrl = platform
      ? `${ontologyConn.baseUrl}/ontology/ai/knowledge-governance`
      : governanceConn.baseUrl;
    const reqHeaders = { ...ontologyHeaders, ...extra };
    if (!platform && state?.token) {
      reqHeaders.tk = state.token;
      delete reqHeaders["X-API-Key"];
    }
    const response = await fetch(baseUrl + route, {
      method: "POST",
      headers: reqHeaders,
      body: JSON.stringify(body),
      redirect: "error",
    });
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok)
      throw new Error(`HTTP ${response.status}: ${JSON.stringify(data)}`);
    return data;
  }
  if (platform && command === "import-knowledge") {
    const response = await fetch(`${ontologyConn.baseUrl}/admin/getBussinessKnowledge`, {
      method: "POST", redirect: "error", headers: ontologyHeaders, body: "{}",
    });
    const result = await response.json();
    if (!response.ok || result.success !== true)
      throw new Error(`HTTP ${response.status}: ${JSON.stringify(result)}`);
    const existing = new Map(Object.entries(result.data));
    const items = args.items.map((item) => {
      const previous = existing.get(item.id);
      const tags = item.tags ?? (previous ? undefined : []);
      return {
        mode: previous ? "update" : "create",
        ...(previous ? { id: previous.knowledgeID } : {}),
        page: "/ontology/knowledge",
        form: {
          knowledgeTitle: item.title,
          knowledgeText: item.text,
          ...(tags !== undefined ? { knowledgeTags: tags } : {}),
          ...(!previous ? { status: 0 } : {}),
        },
      };
    });
    console.log(JSON.stringify({ items }, null, 2));
    return;
  }
  try {
    state = JSON.parse(await readFile(stateFile, "utf8"));
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (platform) {
    if (command === "close") throw new Error("Platform write windows close with the real run; close is only for external work");
    const recordId = command === "begin" ? args.id : state?.id;
    // The host reopens the same window within a run and binds a new window on the next run.
    const response = await fetch(governanceConn.baseUrl, {
      method: "POST", redirect: "error", headers: governanceHeaders,
      body: JSON.stringify(recordId ? { recordId } : {}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(`HTTP ${response.status}: ${JSON.stringify(result)}`);
    state = result;
    await mkdir("work", { recursive: true });
    await writeFile(stateFile, JSON.stringify({ id: state.id }));
    if (command === "begin") {
      console.log(JSON.stringify({ id: state.id, sessionId: state.sessionId, runId: state.runId, expiresAt: state.expiresAt }));
      return;
    }
  }
  if (!platform && (command === "begin" || !state)) {
    await mkdir("work", { recursive: true });
    let key = randomUUID();
    const input = {
      ...((args.id ?? state?.id) ? { id: args.id ?? state.id } : {}),
      message:
        command === "begin"
          ? (args.message ?? "Govern knowledge through standard skills")
          : "Govern knowledge through standard skills",
    };
    try {
      const pending = JSON.parse(
        await readFile("work/.governance-begin.json", "utf8"),
      );
      if (JSON.stringify(pending.input) !== JSON.stringify(input))
        throw new Error("A different begin intent is unresolved");
      key = pending.key;
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
    await writeFile(
      "work/.governance-begin.json",
      JSON.stringify({ key, input }),
    );
    state = await call("/skill-runs", input, { "Idempotency-Key": key });
    await writeFile(stateFile, JSON.stringify(state));
    await rm("work/.governance-begin.json", { force: true });
    if (command === "begin") {
      console.log(JSON.stringify(state));
      return;
    }
  }
  if (command === "close") {
    await call(`/${state.id}/skill-runs/${state.runId}/close`, {});
    console.log("Closed");
    return;
  }
  if (!actions[command])
    throw new Error("Unknown governance command; see SKILL.md");
  const result = await call(
    `/${state.id}/runs/${state.runId}/actions/${actions[command]}`,
    args,
    platform ? {} : {
      "X-Ontomato-Session-Id": state.sessionId,
      "X-Ontomato-Run-Id": state.runId,
    },
  );
  console.log(JSON.stringify(result, null, 2));
}

main().catch((error) => {
  console.error(`✗ ${error instanceof Error ? error.message : String(error)}`);
  process.exit(1);
});
