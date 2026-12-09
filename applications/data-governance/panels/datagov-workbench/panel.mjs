import { onBeforeUnmount, onMounted, ref } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

// The governance entry hosts the fused workbench and relays exactly four
// messages to it. Everything else stays inside the frame: the platform session,
// the domain, and the application admission never reach the embedded page.
const GOVERNANCE_AGENT_ID = "2d8d0066-b9f4-578a-8799-ef10197f931f";

const KNOWLEDGE_DRAFTS = new Map([
  ['document', '我想从资料提取知识。请先让我添加文档或粘贴原文，再提取候选条目，逐条列出原文依据与来源。先供我审阅，不要自动导入或发布。'],
  ['datasource', '我想从当前域已授权的数据源提取知识。请先确认数据源和范围，然后给出带证据的候选条目，先供我审阅，不要自动导入或发布。'],
  ['interview', '请逐题访谈梳理业务需求。只生成带依据的候选知识，先供我审阅，不要自动导入或发布。'],
]);

await mountPanel({
  setup() {
    const panel = usePanelContext();
    const frame = ref(null);
    const phase = ref("loading");
    const chatUrl = ref("");
    let timer;
    let token;
    let origin;

    function requestId(value) {
      return typeof value === "string" && /^[0-9a-f-]{20,80}$/.test(value);
    }

    function reply(event, type, requestIdValue, status, payload) {
      if (!frame.value || event.source !== frame.value.contentWindow) return;
      event.source.postMessage({ type, token, requestId: requestIdValue, status, data: payload }, origin);
    }

    async function start() {
      if (!frame.value) return;
      clearTimeout(timer);
      phase.value = "loading";
      const url = new URL(frame.value.dataset.workbenchUrl);
      origin = url.origin;
      token = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16)).join("-");
      url.searchParams.set("datagovPreviewReady", token);
      // The module opens as the reader, not as a shared service account: exchange
      // the platform session for a backend session before the frame loads.
      try {
        const platformSession = window.localStorage.getItem("data_agent_token");
        if (platformSession) {
          // The platform serves the exchange itself: same origin, no bridge.
          const match = /\/project\/(\d+)\//.exec(url.pathname);
          const query = match ? `?projectId=${Number(match[1])}` : "";
          const response = await fetch(`/api/datagov-session${query}`, {
            method: "POST",
            headers: { tk: platformSession },
          });
          if (response.ok) {
            const body = await response.json();
            if (body && typeof body.accessToken === "string" && body.accessToken) {
              url.searchParams.set("datagovSession", body.accessToken);
            }
          }
        }
      } catch {
        // Fall back to the preview's own sign-in; the frame still opens.
      }
      frame.value.src = url.href;
      timer = setTimeout(() => { phase.value = "timeout"; }, 20000);
    }

    // The conversation must not replace the governance module: show the
    // platform chat in place, same origin as this panel, over the workbench.
    function openChat(query) {
      chatUrl.value = `/agents/chat?${query}`;
    }
    function closeChat() { chatUrl.value = ""; }

    async function answerSyncRead(event) {
      const { operation, requestId: id, page, batchId } = event.data;
      if (!requestId(id)) return;
      const list = operation === "list" && Number.isInteger(page) && page >= 1 && page <= 100;
      const detail = operation === "detail" && typeof batchId === "string" && /^[1-9]\d{0,18}$/.test(batchId);
      if (!list && !detail) return;
      try {
        const member = await panel.instance.memberContext("syncRecords");
        const state = await member.data.read("records", { request: list ? `/releases?page=${page}` : `/releases/${batchId}` });
        const field = state && state.status === "ready" ? state.value?.fields?.data : null;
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

    async function answerTables(event) {
      const { requestId: id, schema, limit, datasourceId } = event.data;
      if (!requestId(id)) return;
      try {
        const session = window.localStorage.getItem("data_agent_token");
        if (!session) return reply(event, "datagov:source-tables-result", id, 401);
        const query = new URLSearchParams();
        if (typeof schema === "string" && schema) query.set("schema", schema);
        if (Number.isInteger(limit) && limit > 0) query.set("limit", String(limit));
        if (typeof datasourceId === "string" && datasourceId) query.set("datasourceId", datasourceId);
        const suffix = query.toString() ? `?${query}` : "";
        const response = await fetch(`/api/data-query/platform/fusion/tables${suffix}`, {
          headers: { tk: session },
          credentials: "same-origin",
        });
        if (!response.ok) return reply(event, "datagov:source-tables-result", id, response.status);
        const body = await response.json();
        const data = body && body.success === false ? null : body && body.data;
        reply(event, "datagov:source-tables-result", id, data ? 200 : 502, data);
      } catch {
        reply(event, "datagov:source-tables-result", id, 503);
      }
    }

    function onMessage(event) {
      if (!frame.value || event.source !== frame.value.contentWindow || event.origin !== origin) return;
      const data = event.data;
      if (!data || data.token !== token) return;
      switch (data.type) {
        case "datagov:workbench-ready":
          clearTimeout(timer);
          phase.value = "ready";
          break;
        case "datagov:knowledge-draft": {
          const prefill = KNOWLEDGE_DRAFTS.get(data.action);
          if (!prefill) return;
          openChat(new URLSearchParams({ agentId: GOVERNANCE_AGENT_ID, agentKind: "knowledge-governance", prefill }));
          break;
        }
        case "datagov:chat-open": {
          const prompt = typeof data.prompt === "string" ? data.prompt.slice(0, 4000).trim() : "";
          if (!prompt) return;
          openChat(new URLSearchParams({ prefill: prompt, agentKind: "knowledge-governance" }));
          break;
        }

        case "datagov:sync-read":
          void answerSyncRead(event);
          break;
        case "datagov:source-tables":
          void answerTables(event);
          break;
        case "datagov:source-catalog":
          void answerSourceCatalog(event);
          break;
      }
    }

    onMounted(() => {
      window.addEventListener("message", onMessage);
      start();
    });
    onBeforeUnmount(() => {
      clearTimeout(timer);
      window.removeEventListener("message", onMessage);
    });
    return { frame, phase, start, chatUrl, closeChat };
  },
});
