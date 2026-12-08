import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

// The governance module is its own three-pane workspace: a module menu, an
// independent conversation, and the page of the selected module. Pages move
// here one at a time; the legacy workbench stays reachable until the last moves.
const MODULES = Object.freeze([
  { key: "ontology.model", label: "本体模型" },
  { key: "files.library", label: "资料库" },
  { key: "knowledge.assets", label: "知识资产" },
  { key: "ontology.data", label: "数据源" },
  { key: "ontology.semantics", label: "问数语义" },
  { key: "project-data-sync", label: "数据同步" },
]);

const KNOWLEDGE_DRAFTS = new Map([
  ['document', '我想从资料提取知识。请先让我添加文档或粘贴原文，再提取候选条目，逐条列出原文依据与来源。先供我审阅，不要自动导入或发布。'],
  ['datasource', '我想从当前域已授权的数据源提取知识。请先确认数据源和范围，然后给出带证据的候选条目，先供我审阅，不要自动导入或发布。'],
  ['interview', '请逐题访谈梳理业务需求。只生成带依据的候选知识，先供我审阅，不要自动导入或发布。'],
]);

const PROMPTS = Object.freeze([
  { key: "interview", label: "需求访谈", hint: "先聊清业务再建模", draft: "请逐题访谈梳理这个域的业务需求，只生成带依据的候选知识，先供我审阅。" },
  { key: "question", label: "问题驱动", hint: "从业务问题出发", draft: "我想从业务问题出发，请先问清目标，再给出带依据的治理建议。" },
  { key: "data", label: "数据驱动", hint: "从数据源结构出发", draft: "请按当前域已授权的数据源结构，提出本体建模的候选对象与关系，先供我审阅。" },
]);
await mountPanel({
  setup() {
    const panel = usePanelContext();
    const state = panel.instance.state;
    const values = state.values;
    const frame = ref(null);
    const PAGE_SIZE = 20;
    const modules = MODULES;
    const syncRows = ref([]);
    const syncTotal = ref(0);
    const syncPage = ref(1);
    const syncLoading = ref(false);
    const syncError = ref("");
    let timer;
    let token;
    let origin;

    const moduleKey = computed(() => String(values.value.moduleKey || MODULES[0].key));
    const moduleLabel = computed(() => (MODULES.find(item => item.key === moduleKey.value) || MODULES[0]).label);
    const legacyOpen = computed(() => values.value.legacyOpen === true);
    const artifact = computed(() => values.value.artifact || null);
    function closeArtifact() { void set({ artifact: null }); }
    const prompts = PROMPTS;
    const skills = ref([]);
    const sources = ref([]);
    const skillsOpen = ref(false);
    const sourcesOpen = ref(false);
    const EMPTY_HINTS = Object.freeze({
      "files.library": "上传文档、访谈纪要或产物，作为治理的证据来源。",
      "knowledge.assets": "从资料或数据源提取的候选知识在这里审阅与沉淀。",
      "ontology.data": "当前域已授权的数据源连接，表与字段随平台接口开放后补齐。",
      "ontology.semantics": "把业务口径固化成可复用的语义定义与指标。",
    });
    const emptyHint = computed(() => EMPTY_HINTS[moduleKey.value] || "该模块的页面正在迁移到平台。");
    const domainLabel = computed(() => panel.instance.domain?.name || panel.instance.domainId || "当前域");
    function usePrompt(prompt) { void set({ draft: prompt.draft }); }

    function append(text) {
      const current = String(values.value.draft || "").trim();
      void set({ draft: current ? `${current}\n${text}` : text });
    }

    async function loadSkills() {
      if (skills.value.length) return;
      try {
        const session = window.localStorage.getItem("data_agent_token");
        const response = await fetch("/api/skills", { headers: session ? { tk: session } : {} });
        if (!response.ok) return;
        const body = await response.json();
        const list = Array.isArray(body.skills) ? body.skills : Array.isArray(body.data?.skills) ? body.data.skills : [];
        skills.value = list.map(item => ({ id: item.id || item.name, name: item.name || item.id, description: item.description || "" }));
      } catch {
        skills.value = [];
      }
    }

    async function loadSources() {
      if (sources.value.length) return;
      try {
        const session = window.localStorage.getItem("data_agent_token");
        const response = await fetch("/api/datagov-sources", { headers: session ? { tk: session } : {}, credentials: "same-origin" });
        if (!response.ok) return;
        const body = await response.json();
        sources.value = Array.isArray(body.sources) ? body.sources : [];
      } catch {
        sources.value = [];
      }
    }

    function toggleSkills() {
      sourcesOpen.value = false;
      skillsOpen.value = !skillsOpen.value;
      if (skillsOpen.value) void loadSkills();
    }

    function toggleSources() {
      skillsOpen.value = false;
      sourcesOpen.value = !sourcesOpen.value;
      if (sourcesOpen.value) void loadSources();
    }

    function useSkill(skill) {
      skillsOpen.value = false;
      append(`请使用技能 ${skill.name}。`);
    }

    function useSource(source) {
      sourcesOpen.value = false;
      append(`引用数据源 ${source.id}（${source.adapterType}）。`);
    }

    if (values.value.agentId && !values.value.agent) {
      void state.setState({ agent: { className: "platform:AgentDefinition", primaryKey: values.value.agentId } });
    }

    const set = patch => state.setState(patch);

    function switchModule(key) {
      void set({ moduleKey: key });
      if (key === "project-data-sync" && !syncRows.value.length) void loadSync(1);
    }

    function newSession() {
      void set({ session: null, sessionId: null, draft: "", artifact: null });
    }

    function openSession(session) {
      void set({ session, sessionId: session.primaryKey, artifact: null });
    }

    function onRunComplete() {
      if (moduleKey.value === "project-data-sync") void loadSync(syncPage.value);
    }

    function formatTime(value) {
      if (!value) return "";
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return String(value);
      return date.toLocaleString("zh-CN", { hour12: false });
    }

    async function loadSync(page) {
      const target = Number.isInteger(page) && page >= 1 ? page : 1;
      syncLoading.value = true;
      syncError.value = "";
      try {
        const member = await panel.instance.memberContext("syncRecords");
        const snapshot = await member.data.read("records", { request: `/releases?page=${target}` });
        const field = snapshot && snapshot.status === "ready" ? snapshot.value?.fields?.data : null;
        if (!field || field.kind !== "json" || !field.value || !Array.isArray(field.value.items)) {
          throw new Error(snapshot && snapshot.status === "forbidden" ? "没有查看同步批次的权限" : "平台没有返回同步批次");
        }
        syncRows.value = field.value.items;
        syncTotal.value = Number(field.value.total) || field.value.items.length;
        syncPage.value = target;
      } catch (error) {
        syncRows.value = [];
        syncError.value = (error && error.message) || "读取同步批次失败";
      } finally {
        syncLoading.value = false;
      }
    }

    function openLegacy() {
      void set({ legacyOpen: true });
      window.requestAnimationFrame(() => start());
    }

    function toggleLegacy() {
      if (legacyOpen.value) {
        void set({ legacyOpen: false });
        clearTimeout(timer);
        return;
      }
      openLegacy();
    }

    function start() {
      if (!frame.value) return;
      clearTimeout(timer);
      const url = new URL(frame.value.dataset.workbenchUrl);
      origin = url.origin;
      token = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16)).join("-");
      url.searchParams.set("datagovPreviewReady", token);
      frame.value.src = url.href;
    }

    function requestId(value) {
      return typeof value === "string" && /^[0-9a-f-]{20,80}$/.test(value);
    }

    function reply(event, type, requestIdValue, status, payload) {
      if (!frame.value || event.source !== frame.value.contentWindow) return;
      event.source.postMessage({ type, token, requestId: requestIdValue, status, data: payload }, origin);
    }

    async function answerSyncRead(event) {
      const { operation, requestId: id, page, batchId } = event.data;
      if (!requestId(id)) return;
      const list = operation === "list" && Number.isInteger(page) && page >= 1 && page <= 100;
      const detail = operation === "detail" && typeof batchId === "string" && /^[1-9]\d{0,18}$/.test(batchId);
      if (!list && !detail) return;
      try {
        const member = await panel.instance.memberContext("syncRecords");
        const snapshot = await member.data.read("records", { request: list ? `/releases?page=${page}` : `/releases/${batchId}` });
        const field = snapshot && snapshot.status === "ready" ? snapshot.value?.fields?.data : null;
        if (!field || field.kind !== "json" || !field.value || typeof field.value !== "object") {
          return reply(event, "datagov:sync-result", id, 503);
        }
        reply(event, "datagov:sync-result", id, 200, field.value);
      } catch (error) {
        reply(event, "datagov:sync-result", id, (error && error.status) || 503);
      }
    }

    async function answerSourceCatalog(event) {
      const { requestId: id } = event.data;
      if (!requestId(id)) return;
      try {
        const session = window.localStorage.getItem("data_agent_token");
        if (!session) return reply(event, "datagov:source-catalog-result", id, 401);
        const response = await fetch("/api/datagov-sources", { headers: { tk: session }, credentials: "same-origin" });
        if (!response.ok) return reply(event, "datagov:source-catalog-result", id, response.status);
        const body = await response.json();
        reply(event, "datagov:source-catalog-result", id, 200, Array.isArray(body.sources) ? body.sources : []);
      } catch {
        reply(event, "datagov:source-catalog-result", id, 503);
      }
    }

    function onMessage(event) {
      if (!frame.value || event.source !== frame.value.contentWindow || event.origin !== origin) return;
      const data = event.data;
      if (!data || data.token !== token) return;
      switch (data.type) {
        case "datagov:open-sync":
          switchModule("project-data-sync");
          break;
        case "datagov:knowledge-draft": {
          const prefill = KNOWLEDGE_DRAFTS.get(data.action);
          if (prefill) void set({ draft: prefill });
          break;
        }
        case "datagov:chat-open": {
          const prompt = typeof data.prompt === "string" ? data.prompt.slice(0, 4000).trim() : "";
          if (prompt) void set({ draft: prompt });
          break;
        }
        case "datagov:sync-read":
          void answerSyncRead(event);
          break;
        case "datagov:source-catalog":
          void answerSourceCatalog(event);
          break;
      }
    }

    onMounted(() => {
      window.addEventListener("message", onMessage);
      if (legacyOpen.value) start();
    });
    onBeforeUnmount(() => {
      clearTimeout(timer);
      window.removeEventListener("message", onMessage);
    });

    return {
      frame, modules, moduleKey, moduleLabel, legacyOpen, prompts, usePrompt, emptyHint, artifact, closeArtifact,
      syncRows, syncTotal, syncPage, syncLoading, syncError, PAGE_SIZE,
      switchModule, newSession, openSession, onRunComplete, formatTime, loadSync,
      openLegacy, toggleLegacy, start, skills, sources, skillsOpen, sourcesOpen, toggleSkills, toggleSources, useSkill, useSource,
    };
  },
});
