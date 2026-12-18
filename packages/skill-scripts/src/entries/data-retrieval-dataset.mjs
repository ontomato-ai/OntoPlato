import { assertResponseOk, readJsonResponse, reportError, responseError } from "../shared/http-error.mjs";
import { writeFile, mkdir, rename, rm } from "node:fs/promises";
import { randomUUID, createHash } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { collectFunctionFiles, fileArguments, readJsonFile as json } from "../shared/function-files.mjs";
import { resolveConnection } from "../shared/connection.mjs";

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
async function main() {
  const [command, ...flags] = process.argv.slice(2);
  const active = flags.includes("--active");
  const args = flags.filter(flag => flag !== "--active");
  if (!["deliver", "preview", "begin", "close"].includes(command))
    throw new Error("Use deliver work/query.json --meta @delivery.json [--out outputs/result.dataset.json]");
  const { files, options } = fileArguments(args, ["--meta", "--params", "--out"]);
  const retrievalConn = await resolveConnection("retrieval", {
    cwd: process.cwd(),
    skillDir,
    requireAuth: false,
  });
  const ontologyConn = active
    ? await resolveConnection("ontology", {
        cwd: process.cwd(),
        skillDir,
        requireAuth: false,
      })
    : null;
  const correlationId = retrievalConn.headers["X-Correlation-Id"] ?? randomUUID();
  const baseHeaders = {
    "content-type": "application/json",
    ...(active ? ontologyConn.headers : retrievalConn.headers),
    "X-Correlation-Id": correlationId,
  };
  const activeCallbackHeaders = {
    "content-type": "application/json",
    ...retrievalConn.headers,
    "X-Correlation-Id": correlationId,
  };
  let input = {};
  if (command === "begin") input = await json(files[0]);
  else if (command !== "close") {
    if (!options["--meta"]) throw new Error("--meta @delivery.json is required");
    const { columnLabels, ...description } = await json(options["--meta"]);
    const sourceFiles = await collectFunctionFiles(files, "work");
    input = { ...description, recipe: {
      kind: "files", files: sourceFiles,
      parameters: options["--params"] ? await json(options["--params"]) : {}, columnLabels,
    } };
  }
  async function call(route, body, extra = {}, raw = false) {
    const useCallback = !active && retrievalConn.mode === "callback";
    let operation;
    if (useCallback) {
      const match=route.match(/^\/([^/]+)\/runs\/([^/]+)\/outputs(?:\/([^/]+)(\/content)?)?$/);
      const close=route.match(/^\/([^/]+)\/skill-runs\/([^/]+)\/close$/);
      if(route==="/skill-runs")operation={operation:"begin",key:extra["Idempotency-Key"],input:body};
      else if(close)operation={operation:"close",retrievalId:close[1],retrievalRunId:close[2]};
      else if(match)operation={operation:body===undefined?(match[4]?"content":"status"):"submit",retrievalId:match[1],retrievalRunId:match[2],key:match[3]??extra["Idempotency-Key"],...(body===undefined?{}:{input:body})};
      else throw new Error("Unsupported host retrieval operation");
    }
    const targetUrl = useCallback
      ? retrievalConn.baseUrl
      : active
        ? `${ontologyConn.baseUrl}/ontology/retrievals${route}`
        : `${retrievalConn.baseUrl}${route}`;
    const response = await fetch(targetUrl, {
      method: useCallback ? "POST" : body === undefined ? "GET" : "POST",
      headers: { ...baseHeaders, ...extra },
      body: useCallback ? JSON.stringify(operation) : body === undefined ? undefined : JSON.stringify(body),
      redirect: "error",
    });
    if (raw) {
      await assertResponseOk(response);
      return response.status === 204 ? null : Buffer.from(await response.arrayBuffer());
    }
    const result = await readJsonResponse(response);
    if (result?.error) throw responseError(response, result);
    return result;
  }
  await mkdir("work", { recursive: true }).catch((error) => {
    if (!["EACCES", "EROFS", "EPERM"].includes(error.code)) throw error;
    throw new Error(`Cannot write work/ in ${process.cwd()}; run this command from the workspace root`);
  });
  let state;
  if (active) {
    if (command === "begin" || command === "close")
      throw new Error("The active retrieval's lifecycle is owned by the platform");
    if (retrievalConn.mode !== "callback")
      throw new Error("--active requires ONTOMATO_RETRIEVAL_CALLBACK_URL and ONTOMATO_EXECUTION_CALLBACK");
    const response = await fetch(retrievalConn.baseUrl, { headers: activeCallbackHeaders, redirect: "error" });
    state = await readJsonResponse(response);
  } else {
    try { state = await json("work/.retrieval-run.json"); }
    catch (error) { if (error.code !== "ENOENT") throw error; }
  }
  if (!active && (command === "begin" || !state)) {
    if (!input.question) throw new Error("External delivery requires begin @question.json first");
    const body = { question: input.question, ...(state?.id ? { retrievalId: state.id } : {}) };
    let key = randomUUID();
    try {
      const pending = await json("work/.retrieval-begin.json");
      if (JSON.stringify(pending.body) !== JSON.stringify(body)) throw new Error("A different begin intent is unresolved");
      key = pending.key;
    } catch (error) { if (error.code !== "ENOENT") throw error; }
    await writeFile("work/.retrieval-begin.json", JSON.stringify({ key, body }));
    state = await call("/skill-runs", body, { "Idempotency-Key": key });
    await writeFile("work/.retrieval-run.json", JSON.stringify(state));
    await rm("work/.retrieval-begin.json", { force: true });
    if (command === "begin") { console.log(JSON.stringify(state)); process.exit(0); }
  }
  if (command === "close") {
    await call(`/${state.id}/skill-runs/${state.runId}/close`, {});
    console.log("Closed"); process.exit(0);
  }
  const hash = createHash("sha256").update(JSON.stringify([state.runId, input])).digest("hex");
  const target = options["--out"] ?? `outputs/result-${hash.slice(0, 12)}.dataset.json`;
  const output = path.resolve(target), outRoot = path.resolve(process.env.ONTOMATO_OUTPUT_DIR ?? "outputs");
  if (!target.endsWith(".dataset.json") || !output.startsWith(outRoot + path.sep))
    throw new Error("Write .dataset.json files under outputs/");
  const keyFile = `work/.dataset-${hash}.json`;
  let key;
  try { key = (await json(keyFile)).key; }
  catch (error) {
    if (error.code !== "ENOENT") throw error;
    key = randomUUID(); await writeFile(keyFile, JSON.stringify({ key }));
  }
  const extra = active ? {} : { "X-Ontomato-Run-Id": state.runId, "X-Ontomato-Session-Id": state.sessionId };
  await call(`/${state.id}/runs/${state.runId}/outputs`, input, { ...extra, "Idempotency-Key": key });
  let result;
  do {
    result = await call(`/${state.id}/runs/${state.runId}/outputs/${key}`, undefined, extra);
    if (result.running) await new Promise((resolve) => setTimeout(resolve, 250));
  } while (result.running);
  if (command === "preview") { console.log(JSON.stringify(result.dataset, null, 2)); process.exit(0); }
  await mkdir(path.dirname(output), { recursive: true });
  const temporary = path.resolve("work", `.dataset-${key}.tmp`);
  await writeFile(temporary, await call(`/${state.id}/runs/${state.runId}/outputs/${key}/content`, undefined, extra, true));
  await rename(temporary, output);
  console.log(JSON.stringify({ path: target, rowCount: result.dataset.rows.length, columns: result.dataset.columns,
    truncation: result.dataset.truncation, receiptId: result.dataset.execution.receiptId,
    ...(result.dataset.rows.length <= 10 ? { rows: result.dataset.rows } : {}),
    filesSha256: result.dataset.recipe.filesSha256 }));
}

main().catch(reportError);
