import { onBeforeUnmount, onMounted, ref } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const panel = usePanelContext();
    const knowledgeDrafts = new Map([
      ['document', '我想从资料提取知识。请先让我添加文档或粘贴原文，再提取候选条目，逐条列出原文依据与来源。先供我审阅，不要自动导入或发布。'],
      ['datasource', '我想从当前域已授权的数据源提取知识。请先确认数据源和范围，然后给出带证据的候选条目，先供我审阅，不要自动导入或发布。'],
      ['interview', '请逐题访谈梳理业务需求。只生成带依据的候选知识，先供我审阅，不要自动导入或发布。'],
    ]);
    const frame = ref(null);
    const phase = ref("loading");
    let timer;
    let token;
    let origin;
    let syncRead;

    async function readSync(event, data) {
      const { requestId, operation } = data;
      if (typeof requestId !== 'string' || !/^[0-9a-f-]{20,80}$/.test(requestId)) return;
      let path;
      if (operation === 'list' && Number.isInteger(data.page) && data.page >= 1 && data.page <= 100) {
        path = `/releases?page=${data.page}`;
      } else if (operation === 'detail' && typeof data.batchId === 'string' && /^[1-9]\d{0,18}$/.test(data.batchId)
        && BigInt(data.batchId) < 2n ** 63n) {
        path = `/releases/${data.batchId}`;
      } else return;
      const target = event.source;
      const requestToken = token;
      const requestOrigin = origin;
      const send = (status, result) => {
        if (token !== requestToken || phase.value !== 'ready' || target !== frame.value?.contentWindow) return;
        target.postMessage({ type: 'datagov:sync-result', token: requestToken, requestId, status, ...(result && { data: result }) }, requestOrigin);
      };
      if (syncRead) { send(429); return; }
      const controller = new AbortController();
      syncRead = controller;
      const timeout = setTimeout(() => controller.abort(), 28000);
      try {
        // Direct panels read through the declared member's data port, not the frame-only context API.
        const instance = panel.instance;
        const result = typeof instance.memberContext === 'function'
          ? await (await instance.memberContext('syncRecords')).data.read('records', { request: path })
          : await panel.readPanelData({ memberPath: [{ member: 'syncRecords' }], dataName: 'records', inputs: { request: path } }, true);
        if (controller.signal.aborted) return;
        if (result.status === 'forbidden') { send(403); return; }
        if (result.status !== 'ready') { send(503); return; }
        const field = result.value?.fields?.data;
        if (field?.kind !== 'json' || !field.value || typeof field.value !== 'object') { send(503); return; }
        send(200, field.value);
      } catch {
        send(503);
      } finally {
        clearTimeout(timeout);
        if (syncRead === controller) syncRead = undefined;
      }
    }

    function start() {
      if (!frame.value) return;
      clearTimeout(timer);
      syncRead?.abort();
      syncRead = undefined;
      phase.value = "loading";
      const url = new URL(frame.value.dataset.workbenchUrl);
      origin = url.origin;
      token = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16)).join("-");
      url.searchParams.set("datagovPreviewReady", token);
      frame.value.src = url.href;
      timer = setTimeout(() => { phase.value = "timeout"; }, 20000);
    }

    function onMessage(event) {
      if (!frame.value || event.source !== frame.value.contentWindow || event.origin !== origin) return;
      if (!event.data || event.data.token !== token) return;
      if (event.data.type === 'datagov:workbench-ready') {
        clearTimeout(timer);
        phase.value = 'ready';
      } else if (event.data.type === 'datagov:sync-read' && phase.value === 'ready') {
        void readSync(event, event.data);
      } else if (event.data.type === 'datagov:knowledge-draft' && phase.value === 'ready') {
        const prefill = knowledgeDrafts.get(event.data.action);
        if (!prefill) return;
        const query = new URLSearchParams({ agentKind: 'knowledge-governance', prefill });
        void panel.navigate(`/agents/chat?${query}`).catch(() => {});
      }
    }

    onMounted(() => {
      window.addEventListener("message", onMessage);
      start();
    });
    onBeforeUnmount(() => {
      token = undefined;
      syncRead?.abort();
      clearTimeout(timer);
      window.removeEventListener("message", onMessage);
    });
    return { frame, phase, start };
  },
});
