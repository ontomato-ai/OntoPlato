import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

const DG_API = "/apps/app-datagov-workbench/api";
const session = { token: "", projectId: 0, expiresAt: 0, pending: null };

function platformHeaders() {
  const headers = { "Content-Type": "application/json" };
  try {
    const token = localStorage.getItem("data_agent_token");
    if (token) headers.tk = token;
    const apiKey = localStorage.getItem("data_agent_apikey");
    if (apiKey) headers["x-api-key"] = apiKey;
  } catch {
    // host may inject credentials
  }
  return headers;
}

async function ensureSession(force = false) {
  const fresh = session.token && session.expiresAt && Date.now() < session.expiresAt - 5000;
  if (!force && fresh) return session;
  if (!force && session.pending) return session.pending;
  session.pending = (async () => {
    const response = await fetch("/api/datagov-session", {
      method: "POST",
      headers: platformHeaders(),
      body: "{}",
      credentials: "same-origin",
    });
    if (!response.ok) throw new Error(`会话桥接失败（HTTP ${response.status}）`);
    const body = await response.json();
    if (!body?.accessToken) throw new Error("平台未返回数据治理访问凭据");
    session.token = body.accessToken;
    session.projectId = Number(body.projectId || 0);
    session.expiresAt = Number(body.expiresAt || 0) * 1000 || Date.now() + 240000;
    if (!session.projectId) {
      const res = await fetch(`${DG_API}/v1/projects`, { headers: { Authorization: `Bearer ${session.token}`, Accept: "application/json" } });
      const json = await res.json().catch(() => null);
      const list = Array.isArray(json) ? json : (json?.data?.projects || json?.data || json?.projects || []);
      session.projectId = Number((Array.isArray(list) ? list[0] : null)?.id || 0);
      if (!session.projectId) throw new Error("当前账号没有可访问的数据治理项目");
    }
    return session;
  })();
  try {
    return await session.pending;
  } finally {
    session.pending = null;
  }
}

async function dgRequest(path, options = {}, retry = true) {
  await ensureSession();
  const headers = {
    Authorization: `Bearer ${session.token}`,
    Accept: "application/json",
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  const response = await fetch(`${DG_API}${path}`, { ...options, headers });
  if (response.status === 401 && retry) {
    await ensureSession(true);
    return dgRequest(path, options, false);
  }
  const text = await response.text();
  let payload = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = text;
  }
  if (!response.ok) {
    const message = payload?.message || payload?.detail?.message || payload?.detail || `请求失败（HTTP ${response.status}）`;
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  if (payload && typeof payload === "object" && payload.code && Number(payload.code) >= 400) {
    throw new Error(payload.message || `请求失败（${payload.code}）`);
  }
  if (payload && typeof payload === "object" && Object.prototype.hasOwnProperty.call(payload, "data")) return payload.data;
  return payload;
}

const TYPE_KEYS = ["term", "rule", "metric"];

await mountPanel({
  setup() {
    const { instance, t, notify } = usePanelContext();
    const values = instance.state.values;
    const activeType = computed({
      get: () => values.value.activeType || "term",
      set: (value) => {
        if (value && values.value.activeType !== value) instance.state.set("activeType", value);
      },
    });

    const loading = ref(false);
    const loadedOnce = ref(false);
    const error = ref("");
    const items = ref([]);
    const page = ref(1);
    const pageSize = ref(20);
    const editor = reactive({
      open: false,
      mode: "create",
      id: null,
      assetType: "term",
      name: "",
      description: "",
      aliases: "",
      expression: "",
      termExample: "",
      tags: "",
      aggregation: "count",
      dimensions: "",
      filters: "",
      refreshMode: "runtime",
      cronExpression: "",
      original: null,
      metadata: {},
      saving: false,
      error: "",
    });
    const deleting = reactive({ open: false, id: null, name: "", busy: false, error: "" });

    function typeKey(type) {
      const value = String(type || "").toLowerCase();
      if (value === "term") return "term";
      if (value === "rule") return "rule";
      if (value === "metric") return "metric";
      return value || "term";
    }

    function typeLabel(type) {
      const key = typeKey(type);
      if (key === "term") return t("dgov.semantics.tabTerm");
      if (key === "rule") return t("dgov.semantics.tabRule");
      if (key === "metric") return t("dgov.semantics.tabMetric");
      return t("dgov.semantics.tabOther");
    }

    const tabStats = computed(() => {
      const counts = new Map();
      for (const item of items.value) {
        const key = typeKey(item.asset_type);
        counts.set(key, (counts.get(key) || 0) + 1);
      }
      const keys = [...TYPE_KEYS];
      for (const key of counts.keys()) if (!keys.includes(key)) keys.push(key);
      return keys.map((key) => ({
        key,
        label: typeLabel(key),
        count: counts.get(key) || 0,
      }));
    });

    const tabs = computed(() => {
      const withItems = tabStats.value.filter((tab) => tab.count > 0);
      return withItems.length ? withItems : tabStats.value.slice(0, 1);
    });

    const filteredItems = computed(() => {
      const active = activeType.value;
      return items.value.filter((item) => typeKey(item.asset_type) === active);
    });

    const pageCount = computed(() => Math.max(1, Math.ceil(filteredItems.value.length / pageSize.value)));
    const pagedItems = computed(() => {
      const current = Math.min(Math.max(1, page.value), pageCount.value);
      const start = (current - 1) * pageSize.value;
      return filteredItems.value.slice(start, start + pageSize.value);
    });

    watch([activeType, pageSize], () => {
      page.value = 1;
    });
    watch(pageCount, (count) => {
      if (page.value > count) page.value = count;
    });
    watch(() => filteredItems.value.length, (length) => {
      if (!length) page.value = 1;
    });

    function selectType(key) {
      if (!key) return;
      activeType.value = key;
    }

    function aiExtract() {
      const prompt = t("dgov.semantics.aiPrompt");
      window.dispatchEvent(new CustomEvent("dgov:open-conversation-draft", {
        detail: { text: prompt, source: "analytics-semantics" },
      }));
      notify?.({ kind: "info", text: t("dgov.semantics.aiSent") });
    }

    function openCreate() {
      editor.open = true;
      editor.mode = "create";
      editor.id = null;
      editor.assetType = TYPE_KEYS.includes(activeType.value) ? activeType.value : "term";
      editor.name = "";
      editor.description = "";
      editor.aliases = "";
      editor.expression = "";
      editor.termExample = "";
      editor.tags = "";
      editor.aggregation = "count";
      editor.dimensions = "";
      editor.filters = "";
      editor.refreshMode = "runtime";
      editor.cronExpression = "";
      editor.original = null;
      editor.metadata = {};
      editor.error = "";
      editor.saving = false;
    }

    function openEdit(item) {
      const metadata = item.metadata && typeof item.metadata === "object" ? JSON.parse(JSON.stringify(item.metadata)) : {};
      const smartqa = metadata.smartqa && typeof metadata.smartqa === "object" ? metadata.smartqa : {};
      const metric = metadata.metric && typeof metadata.metric === "object" ? metadata.metric : {};
      const freshness = metadata.freshness && typeof metadata.freshness === "object" ? metadata.freshness : {};
      const conditions = Array.isArray(item.conditions) ? item.conditions : [];
      const tagList = smartqa.knowledgeTags || smartqa.knowledge_tags || metadata.tags || [];
      editor.open = true;
      editor.mode = "edit";
      editor.id = item.id;
      editor.assetType = typeKey(item.asset_type);
      editor.name = item.name || "";
      editor.description = item.description || "";
      editor.aliases = Array.isArray(item.aliases) ? item.aliases.join(", ") : "";
      editor.expression = item.expression || "";
      editor.termExample = smartqa.termExample || smartqa.term_example || item.term_example || "";
      editor.tags = Array.isArray(tagList) ? tagList.join(", ") : String(tagList || "");
      editor.aggregation = ["count", "sum", "avg", "min", "max", "custom"].includes(metric.aggregation) ? metric.aggregation : "count";
      editor.dimensions = conditions.filter((row) => row?.kind === "dimension").map((row) => row?.value).filter(Boolean).join(", ");
      editor.filters = conditions.filter((row) => row?.kind === "filter").map((row) => row?.value).filter(Boolean).join(", ");
      editor.refreshMode = freshness.mode === "scheduled" ? "scheduled" : "runtime";
      editor.cronExpression = freshness.cron_expression || "";
      editor.original = JSON.parse(JSON.stringify(item));
      editor.metadata = metadata;
      editor.error = "";
      editor.saving = false;
    }

    function closeEditor() {
      if (editor.saving) return;
      editor.open = false;
      editor.error = "";
    }

    function splitList(value) {
      return String(value || "")
        .split(/[,，\n]/)
        .map((part) => part.trim())
        .filter(Boolean);
    }

    function buildPayload() {
      const name = String(editor.name || "").trim();
      if (!name) throw new Error(t("dgov.semantics.nameRequired"));
      const metadata = editor.metadata && typeof editor.metadata === "object" ? { ...editor.metadata } : {};
      const smartqa = metadata.smartqa && typeof metadata.smartqa === "object" ? { ...metadata.smartqa } : {};
      const expression = String(editor.expression || "").trim();
      if (editor.assetType === "term") {
        smartqa.termExample = String(editor.termExample || "").trim();
        delete smartqa.knowledgeTags;
        delete metadata.tags;
      } else if (editor.assetType === "rule") {
        const tags = splitList(editor.tags);
        smartqa.knowledgeTags = tags;
        metadata.tags = tags;
        delete smartqa.termExample;
      } else {
        if (!expression) throw new Error(t("dgov.semantics.exprRequired"));
        metadata.metric = { aggregation: editor.aggregation || "count" };
        if (editor.refreshMode === "scheduled") {
          const cron = String(editor.cronExpression || "").trim();
          metadata.freshness = { mode: "scheduled", ...(cron ? { cron_expression: cron } : {}) };
        } else {
          metadata.freshness = { mode: "runtime" };
        }
        delete smartqa.termExample;
        delete smartqa.knowledgeTags;
        delete metadata.tags;
      }
      metadata.smartqa = smartqa;
      const conditions = editor.assetType === "metric"
        ? [
          ...splitList(editor.dimensions).map((value) => ({ kind: "dimension", value })),
          ...splitList(editor.filters).map((value) => ({ kind: "filter", value })),
        ]
        : [];
      const original = editor.mode === "edit" && editor.original ? editor.original : {};
      return {
        project_id: session.projectId,
        asset_type: editor.assetType,
        name,
        description: String(editor.description || "").trim(),
        aliases: editor.assetType === "term" ? splitList(editor.aliases) : [],
        expression: editor.assetType === "metric" ? expression : "",
        conditions,
        status: "confirmed",
        confidence: Number(original.confidence || 0),
        ontology_refs: original.ontology_refs || original.ontologyRefs || [],
        field_refs: original.field_refs || original.fieldRefs || [],
        question_refs: original.question_refs || original.questionRefs || [],
        evidence_refs: original.evidence_refs || original.evidenceRefs || [],
        metadata,
      };
    }

    async function load() {
      if (loading.value) return;
      loading.value = true;
      error.value = "";
      try {
        await ensureSession();
        const payload = await dgRequest(`/v1/analytics-semantics?project_id=${session.projectId}`);
        const list = Array.isArray(payload?.items) ? payload.items : Array.isArray(payload) ? payload : [];
        items.value = list;
        loadedOnce.value = true;
      } catch (err) {
        error.value = err?.message || String(err);
      } finally {
        loading.value = false;
      }
    }

    function reload() {
      void load();
    }

    async function save() {
      if (editor.saving) return;
      let payload;
      try {
        payload = buildPayload();
      } catch (err) {
        editor.error = err?.message || String(err);
        return;
      }
      editor.saving = true;
      editor.error = "";
      try {
        await ensureSession();
        if (editor.mode === "create") {
          await dgRequest("/v1/analytics-semantics", { method: "POST", body: JSON.stringify(payload) });
          activeType.value = payload.asset_type;
        } else if (editor.id) {
          await dgRequest(`/v1/analytics-semantics/${editor.id}`, { method: "PUT", body: JSON.stringify(payload) });
        }
        notify?.({ kind: "success", text: t("dgov.semantics.saved") });
        editor.open = false;
        await load();
      } catch (err) {
        editor.error = t("dgov.semantics.saveFailed", { error: err?.message || String(err) });
      } finally {
        editor.saving = false;
      }
    }

    function askDelete(item) {
      deleting.open = true;
      deleting.id = item.id;
      deleting.name = item.name || "—";
      deleting.busy = false;
      deleting.error = "";
    }

    async function confirmDelete() {
      if (deleting.busy || !deleting.id) return;
      deleting.busy = true;
      deleting.error = "";
      try {
        await ensureSession();
        await dgRequest(`/v1/analytics-semantics/${deleting.id}?project_id=${session.projectId}`, { method: "DELETE" });
        notify?.({ kind: "success", text: t("dgov.semantics.deleted") });
        deleting.open = false;
        await load();
      } catch (err) {
        deleting.error = t("dgov.semantics.deleteFailed", { error: err?.message || String(err) });
      } finally {
        deleting.busy = false;
      }
    }

    function onKeydown(event) {
      if (event.key !== "Escape") return;
      if (editor.open) closeEditor();
      else if (deleting.open && !deleting.busy) deleting.open = false;
    }

    onMounted(() => {
      void load();
      window.addEventListener("keydown", onKeydown);
    });

    onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));

    return {
      t,
      activeType,
      loading,
      loadedOnce,
      error,
      tabs,
      filteredItems,
      pagedItems,
      page,
      pageCount,
      pageSize,
      editor,
      deleting,
      typeLabel,
      selectType,
      aiExtract,
      openCreate,
      openEdit,
      closeEditor,
      save,
      askDelete,
      confirmDelete,
      reload,
    };
  },
});
