import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { URL, fileURLToPath } from "node:url";

import { createBrowserStorage } from "../applications/data-governance/ui/src/utils/browserStorage.js";
import {
  GOVERNANCE_AUTH_STORAGE_KEYS,
  buildResolvedProjectUrl,
  ensureFusionAccessToken,
  extractRequestedProjectId,
} from "../applications/data-governance/ui/src/utils/fusionSession.js";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  const raw = {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, String(value));
    },
    removeItem(key) {
      map.delete(key);
    },
  };
  return { raw, storage: createBrowserStorage(() => raw), map };
}

function makeEmbeddedWindow(urlString, { embedContext = true } = {}) {
  const parsed = new URL(urlString);
  const replaced = [];
  const win = {
    __DATAGOV_EMBED_CONTEXT__: embedContext ? { origin: parsed.origin, token: "ready-token" } : undefined,
    parent: {},
    location: {
      pathname: parsed.pathname,
      search: parsed.search,
      hash: parsed.hash,
    },
    history: {
      state: { from: "test" },
      replaceState(_state, _title, nextUrl) {
        replaced.push(nextUrl);
        const updated = new URL(nextUrl, parsed.origin);
        win.location.pathname = updated.pathname;
        win.location.search = updated.search;
        win.location.hash = updated.hash;
      },
    },
  };
  return { win, replaced };
}

test("embedded exchange resolves domain project and keeps pathname and query consistent", async () => {
  const { storage, map } = memoryStorage({
    data_agent_token: "platform-token-domain-a",
    accessToken: "stale-token",
    refreshToken: "stale-refresh",
    userInfo: "{\"id\":1}",
    permissionSnapshot: "{\"v\":1}",
    currentProjectId: "99",
  });
  const { win, replaced } = makeEmbeddedWindow(
    "https://platform.example.test/apps/app-datagov-workbench/project/0/workbench?projectId=0&datagovPreviewReady=tok",
  );
  const calls = [];
  const result = await ensureFusionAccessToken({
    win,
    storage,
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return {
        ok: true,
        status: 200,
        async json() {
          return { accessToken: "fresh-gov-token", projectId: 7 };
        },
      };
    },
  });

  assert.deepEqual(result, { embedded: true, ok: true, projectId: "7" });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "/api/datagov-session");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.headers.tk, "platform-token-domain-a");
  assert.equal(map.get("accessToken"), "fresh-gov-token");
  assert.equal(map.has("refreshToken"), false);
  assert.equal(map.has("userInfo"), false);
  assert.equal(map.has("permissionSnapshot"), false);
  assert.equal(map.has("currentProjectId"), false);
  assert.deepEqual(replaced, [
    "/apps/app-datagov-workbench/project/7/workbench?projectId=7&datagovPreviewReady=tok",
  ]);
});

test("embedded exchange without projectId query rewrites path without adding projectId=0", async () => {
  const { storage } = memoryStorage({ data_agent_token: "platform-token-domain-b" });
  const { win, replaced } = makeEmbeddedWindow(
    "https://platform.example.test/apps/app-datagov-workbench/project/0/workbench?datagovPreviewReady=tok",
  );
  const result = await ensureFusionAccessToken({
    win,
    storage,
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      async json() {
        return { accessToken: "fresh-token", projectId: 12 };
      },
    }),
  });

  assert.deepEqual(result, { embedded: true, ok: true, projectId: "12" });
  assert.deepEqual(replaced, [
    "/apps/app-datagov-workbench/project/12/workbench?datagovPreviewReady=tok",
  ]);
});

test("embedded exchange forwards explicit positive projectId", async () => {
  const { storage } = memoryStorage({ data_agent_token: "platform-token-domain-a" });
  const { win, replaced } = makeEmbeddedWindow(
    "https://platform.example.test/apps/app-datagov-workbench/project/5/workbench?projectId=5&datagovPreviewReady=tok",
  );
  const calls = [];
  const result = await ensureFusionAccessToken({
    win,
    storage,
    fetchImpl: async (url) => {
      calls.push(url);
      return {
        ok: true,
        status: 200,
        async json() {
          return { accessToken: "fresh-token", projectId: 5 };
        },
      };
    },
  });

  assert.deepEqual(result, { embedded: true, ok: true, projectId: "5" });
  assert.deepEqual(calls, ["/api/datagov-session?projectId=5"]);
  assert.deepEqual(replaced, []);
});

test("embedded exchange clears prior governance identity when platform token is missing", async () => {
  const { storage, map } = memoryStorage({
    accessToken: "previous-user-token",
    refreshToken: "previous-refresh",
    userInfo: "{\"id\":2}",
    permissionSnapshot: "{\"role\":\"admin\"}",
    currentProjectId: "3",
  });
  const { win } = makeEmbeddedWindow(
    "https://platform.example.test/apps/app-datagov-workbench/project/0/workbench?datagovPreviewReady=tok",
  );
  let called = false;
  const result = await ensureFusionAccessToken({
    win,
    storage,
    fetchImpl: async () => {
      called = true;
      return { ok: true, status: 200, async json() { return {}; } };
    },
  });

  assert.equal(called, false);
  assert.deepEqual(result, { embedded: true, ok: false, reason: "missing_platform_token" });
  for (const key of GOVERNANCE_AUTH_STORAGE_KEYS) {
    assert.equal(map.has(key), false, `expected ${key} to be cleared`);
  }
});

test("embedded exchange clears prior governance identity when session endpoint refuses or fails", async () => {
  for (const fetchImpl of [
    async () => ({ ok: false, status: 403, async json() { return { error: "forbidden" }; } }),
    async () => ({ ok: true, status: 200, async json() { return { accessToken: "" }; } }),
    async () => { throw new Error("network down"); },
  ]) {
    const { storage, map } = memoryStorage({
      data_agent_token: "platform-token",
      accessToken: "previous-user-token",
      refreshToken: "previous-refresh",
      userInfo: "{\"id\":2}",
      permissionSnapshot: "{\"role\":\"admin\"}",
      currentProjectId: "3",
    });
    const { win } = makeEmbeddedWindow(
      "https://platform.example.test/apps/app-datagov-workbench/project/0/workbench?datagovPreviewReady=tok",
    );
    const result = await ensureFusionAccessToken({ win, storage, fetchImpl });

    assert.equal(result.embedded, true);
    assert.equal(result.ok, false);
    for (const key of GOVERNANCE_AUTH_STORAGE_KEYS) {
      assert.equal(map.has(key), false, `expected ${key} to be cleared`);
    }
  }
});

test("standalone governance session is untouched when not embedded in OntoPlato", async () => {
  const { storage, map } = memoryStorage({ accessToken: "standalone-token" });
  const win = {
    location: { pathname: "/project/1/workbench", search: "", hash: "" },
    history: { state: null, replaceState() {} },
  };
  win.parent = win;
  let called = false;
  const result = await ensureFusionAccessToken({
    win,
    storage,
    fetchImpl: async () => {
      called = true;
      return { ok: true, status: 200, async json() { return {}; } };
    },
  });

  assert.equal(called, false);
  assert.deepEqual(result, { embedded: false, ok: true });
  assert.equal(map.get("accessToken"), "standalone-token");
});

test("url helpers ignore project 0 and reconcile both projectId and project_id params", () => {
  assert.equal(extractRequestedProjectId({ pathname: "/apps/app-datagov-workbench/project/0/workbench", search: "?projectId=0" }), "");
  assert.equal(extractRequestedProjectId({ pathname: "/apps/app-datagov-workbench/project/0/workbench", search: "?project_id=9" }), "9");
  assert.equal(
    buildResolvedProjectUrl(
      { pathname: "/apps/app-datagov-workbench/project/0/workbench", search: "?projectId=0&project_id=0&view=ontology", hash: "#top" },
      "14",
    ),
    "/apps/app-datagov-workbench/project/14/workbench?projectId=14&project_id=14&view=ontology#top",
  );
});

test("built-in governance panel keeps session tokens out of iframe URL, detects unavailable service, and sync UI sets shell flag", () => {
  const panelSource = readFileSync(
    path.join(REPO_ROOT, "packages/builtin-panels/governance/datagov-workbench/panel.mjs"),
    "utf8",
  );
  assert.equal(panelSource.includes("datagovSession"), false);
  assert.equal(panelSource.includes("/api/datagov-session"), false);
  assert.equal(panelSource.includes("onFrameLoad"), true);
  assert.equal(panelSource.includes("unavailable"), true);

  const fusionStatic = readFileSync(
    path.join(REPO_ROOT, "services/data-gov-api/backend/app/api/fusion_static.py"),
    "utf8",
  );
  assert.equal(fusionStatic.includes("setTimeout(post"), false);

  const dockerfile = readFileSync(
    path.join(REPO_ROOT, "services/data-gov-api/backend/Dockerfile"),
    "utf8",
  );
  assert.match(dockerfile, /VITE_BASE_PATH=\/apps\/app-datagov-workbench\/sync\/[\s\S]*VITE_DATAGOV_SHELL=ontoplato/);
});
