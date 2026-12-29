import { assertResponseOk, errorBody, payloadError, readJsonResponse, reportError } from "../shared/http-error.mjs";
import { writeFile, link, mkdir, rename, rm } from "node:fs/promises";
import { randomUUID, createHash } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { collectFunctionFiles, fileArguments, readJsonFile as json } from "../shared/function-files.mjs";
import { resolveConnection } from "../shared/connection.mjs";

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

async function deliveryInput(files, meta, parameters = {}) {
  const { columnLabels, ...description } = meta;
  const sourceFiles = await collectFunctionFiles(files, "work");
  return { ...description, recipe: { kind: "files", files: sourceFiles, parameters, columnLabels } };
}

function outputPath(target) {
  const output = path.resolve(target);
  const root = path.resolve(process.env.ONTOMATO_OUTPUT_DIR ?? "outputs");
  if (!target.endsWith(".dataset.json") || !output.startsWith(root + path.sep))
    throw new Error("Write .dataset.json files under outputs/");
  return output;
}

async function deliveryKey(hash) {
  const keyFile = `work/.dataset-${hash}.json`;
  try { return (await json(keyFile)).key; }
  catch (error) { if (error.code !== "ENOENT") throw error; }

  const key = randomUUID();
  const temporary = `work/.dataset-key-${key}.tmp`;
  try {
    await writeFile(temporary, JSON.stringify({ key }), { flag: "wx" });
    try { await link(temporary, keyFile); }
    catch (error) {
      if (error.code !== "EEXIST") throw error;
      return (await json(keyFile)).key;
    }
    return key;
  } finally {
    await rm(temporary, { force: true });
  }
}

async function readBatch(files, options) {
  if (files.length !== 1 || Object.keys(options).length)
    throw new Error("Use deliver-batch @work/deliveries.json [--active]");
  const batch = await json(files[0]);
  if (!Array.isArray(batch) || !batch.length)
    throw new Error("A delivery manifest must contain a non-empty array");
  const outputs = new Set();
  const isObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
  for (const [index, item] of batch.entries()) {
    if (!isObject(item) || !Array.isArray(item.files) || !item.files.length
      || !item.files.every(file => typeof file === "string" && file.length > 0)
      || !isObject(item.meta) || (item.params !== undefined && !isObject(item.params))
      || typeof item.out !== "string")
      throw new Error(`Invalid files, meta, params, or out for delivery ${index + 1}`);
    const output = outputPath(item.out);
    if (outputs.has(output)) throw new Error(`Duplicate delivery output: ${item.out}`);
    outputs.add(output);
  }
  return batch;
}

async function main() {
  const [command, ...flags] = process.argv.slice(2);
  const active = flags.includes("--active");
  const args = flags.filter(flag => flag !== "--active");
  if (!["deliver", "deliver-batch", "preview", "begin", "close"].includes(command))
    throw new Error("Use deliver work/query.json --meta @delivery.json or deliver-batch @work/deliveries.json");
  const { files, options } = fileArguments(args, ["--meta", "--params", "--out"]);
  const batch = command === "deliver-batch" ? await readBatch(files, options) : null;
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
  else if (command === "deliver" || command === "preview") {
    if (!options["--meta"]) throw new Error("--meta @delivery.json is required");
    input = await deliveryInput(files, await json(options["--meta"]),
      options["--params"] ? await json(options["--params"]) : {});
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
    return readJsonResponse(response);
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
  const extra = active ? {} : { "X-Ontomato-Run-Id": state.runId, "X-Ontomato-Session-Id": state.sessionId };
  const route = `/${state.id}/runs/${state.runId}/outputs`;
  async function executeDelivery(input, target) {
    const hash = createHash("sha256").update(JSON.stringify([state.runId, input])).digest("hex");
    target ??= `outputs/result-${hash.slice(0, 12)}.dataset.json`;
    const output = outputPath(target);
    const key = await deliveryKey(hash);
    await call(route, input, { ...extra, "Idempotency-Key": key });
    let result;
    do {
      result = await call(`${route}/${key}`, undefined, extra);
      if (result.running) await new Promise((resolve) => setTimeout(resolve, 250));
    } while (result.running);
    if (result.error) throw payloadError(result.error);
    const { rows, columns, truncation, execution, recipe } = result.dataset;
    if (command === "preview") return result.dataset;
    await mkdir(path.dirname(output), { recursive: true });
    const temporary = path.resolve("work", `.dataset-${randomUUID()}.tmp`);
    try {
      await writeFile(temporary, await call(`${route}/${key}/content`, undefined, extra, true));
      await rename(temporary, output);
    } finally {
      await rm(temporary, { force: true });
    }
    return { path: target, rowCount: rows.length, columns, truncation, receiptId: execution.receiptId,
      ...(rows.length <= 10 ? { rows } : {}), filesSha256: recipe.filesSha256 };
  }

  if (!batch) {
    const result = await executeDelivery(input, options["--out"]);
    console.log(JSON.stringify(result, null, command === "preview" ? 2 : undefined));
    return;
  }
  for (const { files, meta, params, out } of batch) {
    try {
      const result = await executeDelivery(await deliveryInput(files, meta, params), out);
      console.log(JSON.stringify(result));
    } catch (error) {
      const { status, code, message, params } = errorBody(error);
      console.log(JSON.stringify({ path: out, error: { status, code, message, params } }));
      process.exitCode = 1;
    }
  }
}

main().catch(reportError);
