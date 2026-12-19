import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

const DG_API = "/apps/app-datagov-workbench/api";
const GRAPH_W = 520;
const GRAPH_H = 460;

const dgSession = { token: "", projectId: 0, expiresAt: 0, pending: null };

function platformHeaders() {
  const headers = { "Content-Type": "application/json" };
  try {
    const token = localStorage.getItem("data_agent_token");
    if (token) headers.tk = token;
    const apiKey = localStorage.getItem("data_agent_apikey");
    if (apiKey) headers["x-api-key"] = apiKey;
  } catch {
    // Storage is optional; the host may also inject the credential for the request.
  }
  return headers;
}

async function ensureSession(force = false) {
  const fresh = dgSession.token && dgSession.expiresAt && Date.now() < dgSession.expiresAt - 5000;
  if (!force && fresh) return dgSession;
  if (!force && dgSession.pending) return dgSession.pending;
  dgSession.pending = (async () => {
    const response = await fetch("/api/datagov-session", {
      method: "POST",
      headers: platformHeaders(),
      body: "{}",
      credentials: "same-origin",
    });
    if (!response.ok) {
      throw new Error(`会话桥接失败（HTTP ${response.status}）`);
    }
    const body = await response.json();
    if (!body?.accessToken) throw new Error("平台未返回数据治理访问凭据");
    dgSession.token = body.accessToken;
    dgSession.projectId = Number(body.projectId || 0);
    dgSession.expiresAt = Number(body.expiresAt || 0) * 1000 || Date.now() + 240000;
    if (!dgSession.projectId) {
      const projectResponse = await dgRaw("/v1/projects", { headers: dgAuthHeaders() });
      const projectPayload = await projectResponse.json().catch(() => null);
      const list = Array.isArray(projectPayload) ? projectPayload : (projectPayload?.data?.projects || projectPayload?.data || projectPayload?.projects || []);
      const first = Array.isArray(list) ? list[0] : null;
      dgSession.projectId = Number(first?.id || 0);
      if (!dgSession.projectId) throw new Error("当前账号没有可访问的数据治理项目");
    }
    return dgSession;
  })();
  try {
    return await dgSession.pending;
  } finally {
    dgSession.pending = null;
  }
}

function dgAuthHeaders() {
  return { Authorization: `Bearer ${dgSession.token}`, Accept: "application/json" };
}

async function dgRaw(path, options = {}) {
  return fetch(`${DG_API}${path}`, {
    ...options,
    headers: { ...(options.headers || {}) },
  });
}

async function dgRequest(path, options = {}, retry = true) {
  await ensureSession();
  const headers = {
    ...dgAuthHeaders(),
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  const response = await dgRaw(path, { ...options, headers });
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
  if (payload && typeof payload === "object" && Object.prototype.hasOwnProperty.call(payload, "data")) {
    return payload.data;
  }
  return payload;
}

function dgGet(path) {
  return dgRequest(path, { method: "GET" });
}

const TYPE_LABELS = {
  excel: "Excel 数据源",
  csv: "CSV 文件",
  json: "JSON 文件",
  jsonl: "JSONL 文件",
  file: "文件型数据源",
  postgresql: "PostgreSQL",
  mysql: "MySQL",
  oracle: "Oracle",
  sqlserver: "SQL Server",
  dm: "达梦 DM",
  polardb: "PolarDB",
  sqlite: "SQLite",
  mongodb: "MongoDB",
  redis: "Redis",
};

const DEFAULT_PORTS = {
  postgresql: 5432,
  mysql: 3306,
  oracle: 1521,
  sqlserver: 1433,
  dm: 5236,
  polardb: 3306,
  mongodb: 27017,
  redis: 6379,
};

function typeLabel(type) {
  return TYPE_LABELS[String(type || "").toLowerCase()] || String(type || "数据源");
}

await mountPanel({
  setup() {
    const { instance, t, notify } = usePanelContext();
    const values = instance.state.values;
    const selectedTableKey = computed({
      get: () => values.value.selectedTableKey || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.selectedTableKey || "") !== next) instance.state.set("selectedTableKey", next);
      },
    });

    const loading = ref(false);
    const loadedOnce = ref(false);
    const error = ref("");
    const groups = ref([]);
    const openSources = ref(new Set());
    const query = ref("");
    const sourceFilter = ref("");
    const statusFilter = ref("");
    const onlyModeled = ref(false);
    const onlyChanged = ref(false);
    const excludedTableKeys = ref(new Set());
    const changedTableKeys = ref(new Set());
    const changes = ref([]);
    const policy = ref(null);
    const scopeRevision = ref(null);
    const scopeSummary = ref({ included: 0, excluded: 0 });
    const scopeItems = ref([]);
    const scopeSaving = ref(false);
    const preview = reactive({ loading: false, columns: [], rows: [], error: "" });
    const scanningIds = ref(new Set());
    const recognizingIds = ref(new Set());
    const FILE_SOURCE_TYPES = new Set(["excel", "csv", "json", "jsonl", "parquet", "sql", "file"]);
    const connectors = ref([]);
    const modal = reactive({ open: false, kind: "", title: "", loading: false, error: "" });
    const quality = reactive({
      sourceId: 0,
      sourceName: "",
      report: null,
      findings: [],
      summary: null,
      loading: false,
      running: false,
      runId: "",
      runStatus: "",
      message: "",
      error: "",
    });
    const QUALITY_DIMENSIONS = [
      { key: "completeness", label: "完整性" },
      { key: "accuracy", label: "准确性" },
      { key: "consistency", label: "一致性" },
      { key: "uniqueness", label: "唯一性" },
      { key: "validity", label: "有效性" },
      { key: "identifiability", label: "可识别性" },
    ];
    const QUALITY_LEVELS = {
      excellent: "优秀",
      good: "良好",
      fair: "一般",
      poor: "较差",
      unknown: "待补充依据",
      partial: "部分评估",
    };
    let qualityPollTimer = null;
    const createForm = reactive({
      type: "postgresql",
      name: "",
      host: "",
      port: 5432,
      database: "",
      schema: "",
      username: "",
      password: "",
      testing: false,
      saving: false,
      message: "",
      messageTone: "",
    });
    const editForm = reactive({
      id: 0,
      name: "",
      description: "",
      saving: false,
      message: "",
    });
    const confirmBox = reactive({
      open: false,
      title: "",
      message: "",
      confirmText: "",
      danger: false,
      running: false,
      error: "",
      run: null,
    });
    const tableEdit = reactive({ open: false, alias: "", saving: false, error: "" });
    const columnEdit = reactive({ name: "", alias: "", description: "", saving: false, error: "" });
    const pkEdit = reactive({ open: false, selected: [], saving: false, error: "" });
    const batchMode = ref(false);
    const batchSelected = ref(new Set());
    let listenersAttached = false;

    const connectorOptions = computed(() => {
      const list = connectors.value.length
        ? connectors.value
        : Object.keys(DEFAULT_PORTS).map((type) => ({ type, name: typeLabel(type) }));
      return list.filter((item) => item && item.type);
    });

    const sourceOptions = computed(() => groups.value.map((group) => ({ id: group.id, name: group.name })));

    const allTables = computed(() => groups.value.flatMap((group) => group.tables));

    const excludedSet = computed(() => excludedTableKeys.value);
    const changedSet = computed(() => changedTableKeys.value);

    function tableMatchesQuery(table, keyword) {
      if (!keyword) return true;
      if ((table.alias || "").toLowerCase().includes(keyword)) return true;
      if ((table.tableName || "").toLowerCase().includes(keyword)) return true;
      if ((table.sourceName || "").toLowerCase().includes(keyword)) return true;
      return table.columns.some((column) =>
        (column.name || "").toLowerCase().includes(keyword)
        || (column.alias || "").toLowerCase().includes(keyword),
      );
    }

    const filteredGroups = computed(() => {
      const keyword = query.value.trim().toLowerCase();
      const filterSource = sourceFilter.value;
      const filterStatus = statusFilter.value;
      const result = [];
      for (const group of groups.value) {
        if (filterSource && String(group.id) !== String(filterSource)) continue;
        if (filterStatus === "connected" && group.status !== "connected") continue;
        if (filterStatus === "attention" && group.status === "connected") continue;
        const tables = group.tables.filter((table) => {
          if (onlyModeled.value && excludedSet.value.has(table.key)) return false;
          if (onlyChanged.value && !changedSet.value.has(table.key)) return false;
          return tableMatchesQuery(table, keyword);
        });
        if (!tables.length && (keyword || filterSource || filterStatus || onlyModeled.value || onlyChanged.value)) continue;
        result.push({ ...group, tables });
      }
      return result;
    });

    const graphTables = computed(() => filteredGroups.value.flatMap((group) => group.tables));

    const activeSource = computed(() => {
      const visible = filteredGroups.value;
      if (!visible.length) return null;
      const selected = selectedTable.value;
      if (selected) {
        const group = visible.find((item) => item.id === selected.sourceId);
        if (group) return group;
      }
      const firstGroup = groups.value[0];
      if (!firstGroup) return null;
      const visibleGroup = visible.find((item) => item.id === firstGroup.id) || visible[0];
      return {
        ...firstGroup,
        tables: visibleGroup.tables,
        tableCount: visibleGroup.tables.length,
        fieldCount: visibleGroup.tables.reduce((sum, table) => sum + table.columns.length, 0),
      };
    });

    const centerW = computed(() => {
      const name = activeSource.value?.name || "";
      return Math.max(180, Math.min(360, 64 + name.length * 12));
    });

    const ringRx = 148;
    const ringRy = 148;
    const haloR = ringRx + 40;
    const centerTitleY = GRAPH_H / 2 - haloR + 16;

    const graphNodes = computed(() => {
      const list = graphTables.value;
      const count = list.length;
      if (!count) return [];
      const cx = GRAPH_W / 2;
      const cy = GRAPH_H / 2;
      return list.map((table, index) => {
        const angle = (-Math.PI / 2) + (Math.PI * 2 * index) / count;
        return {
          table,
          x: cx + ringRx * Math.cos(angle),
          y: cy + ringRy * Math.sin(angle),
          label: table.alias || table.tableName,
        };
      });
    });

    const selectedTable = computed(() => {
      const key = selectedTableKey.value;
      if (!key) return null;
      return allTables.value.find((table) => table.key === key) || null;
    });

    function isSourceOpen(id) {
      return openSources.value.has(id);
    }

    function toggleSource(id) {
      const next = new Set(openSources.value);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      openSources.value = next;
    }

    function resetDetailEdits() {
      tableEdit.open = false;
      tableEdit.saving = false;
      tableEdit.error = "";
      columnEdit.name = "";
      columnEdit.saving = false;
      columnEdit.error = "";
      pkEdit.open = false;
      pkEdit.saving = false;
      pkEdit.error = "";
      pkEdit.selected = [];
    }

    function selectTable(key) {
      if (selectedTableKey.value !== key) resetDetailEdits();
      selectedTableKey.value = selectedTableKey.value === key ? "" : key;
      if (selectedTableKey.value) void loadTablePreview(selectedTableKey.value);
    }

    function clearSelection() {
      resetDetailEdits();
      selectedTableKey.value = "";
      preview.rows = [];
      preview.columns = [];
      preview.error = "";
      preview.loading = false;
    }

    function previewCell(value) {
      if (value === null || value === undefined) return "NULL";
      const text = typeof value === "object" ? JSON.stringify(value) : String(value);
      return text.length > 36 ? `${text.slice(0, 36)}…` : text;
    }

    async function loadTablePreview(key) {
      const table = allTables.value.find((item) => item.key === key);
      if (!table) {
        preview.rows = [];
        preview.columns = [];
        preview.error = "";
        preview.loading = false;
        return;
      }
      preview.loading = true;
      preview.error = "";
      try {
        await ensureSession();
        const query = new URLSearchParams({
          project_id: String(dgSession.projectId),
          table_name: table.tableName,
          schema_name: table.schemaName || "public",
          limit: "8",
        });
        if (table.tableRef) query.set("table_ref", table.tableRef);
        const payload = await dgRequest(`/v1/data-access/sources/${table.sourceId}/preview?${query.toString()}`);
        const rows = Array.isArray(payload?.rows) ? payload.rows : [];
        const columns = (Array.isArray(payload?.columns) ? payload.columns : (rows[0] ? Object.keys(rows[0]) : []))
          .map((column) => String(column || ""))
          .filter((column) => column && !column.startsWith("__datagov"))
          .slice(0, 6);
        preview.columns = columns;
        preview.rows = rows.slice(0, 8).map((row) => {
          const next = {};
          for (const column of columns) next[column] = row?.[column];
          return next;
        });
      } catch (err) {
        preview.error = t("dgov.source.previewFailed", { error: err?.message || String(err) });
      } finally {
        preview.loading = false;
      }
    }

    function isFileSource(table) {
      return FILE_SOURCE_TYPES.has(String(table?.sourceType || "").toLowerCase());
    }

    function startTableEdit() {
      const table = selectedTable.value;
      if (!table || !isFileSource(table) || tableEdit.saving) return;
      columnEdit.name = "";
      pkEdit.open = false;
      tableEdit.alias = table.alias || "";
      tableEdit.error = "";
      tableEdit.open = true;
    }

    function cancelTableEdit() {
      if (tableEdit.saving) return;
      tableEdit.open = false;
      tableEdit.error = "";
    }

    async function saveTableEdit() {
      const table = selectedTable.value;
      if (!table || tableEdit.saving) return;
      tableEdit.saving = true;
      tableEdit.error = "";
      try {
        await ensureSession();
        await dgRequest(`/v1/data-access/sources/${table.sourceId}/tables/${encodeURIComponent(table.tableName)}/comment?project_id=${dgSession.projectId}`, {
          method: "PUT",
          body: JSON.stringify({ table_comment: String(tableEdit.alias || "").trim() }),
        });
        notify?.({ kind: "success", text: t("dgov.source.tableCommentSaved") });
        tableEdit.open = false;
        const key = table.key;
        await loadData();
        selectedTableKey.value = key;
      } catch (err) {
        tableEdit.error = t("dgov.source.updateFailed", { error: err?.message || String(err) });
      } finally {
        tableEdit.saving = false;
      }
    }

    function startPkEdit() {
      const table = selectedTable.value;
      if (!table || !isFileSource(table) || pkEdit.saving) return;
      tableEdit.open = false;
      columnEdit.name = "";
      pkEdit.selected = Array.isArray(table.primaryKey) ? [...table.primaryKey] : [];
      pkEdit.error = "";
      pkEdit.open = true;
    }

    function togglePkColumn(name) {
      if (pkEdit.saving || !name) return;
      const next = new Set(pkEdit.selected || []);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      pkEdit.selected = [...next];
    }

    function cancelPkEdit() {
      if (pkEdit.saving) return;
      pkEdit.open = false;
      pkEdit.error = "";
    }

    async function savePkEdit() {
      const table = selectedTable.value;
      if (!table || pkEdit.saving) return;
      pkEdit.saving = true;
      pkEdit.error = "";
      try {
        await ensureSession();
        await dgRequest(`/v1/data-access/sources/${table.sourceId}/tables/${encodeURIComponent(table.tableName)}/primary-key?project_id=${dgSession.projectId}`, {
          method: "PUT",
          body: JSON.stringify({ primary_key_fields: Array.isArray(pkEdit.selected) ? pkEdit.selected : [] }),
        });
        notify?.({ kind: "success", text: t("dgov.source.primaryKeySaved") });
        pkEdit.open = false;
        const key = table.key;
        await loadData();
        selectedTableKey.value = key;
      } catch (err) {
        pkEdit.error = t("dgov.source.updateFailed", { error: err?.message || String(err) });
      } finally {
        pkEdit.saving = false;
      }
    }

    function startColumnEdit(column) {
      const table = selectedTable.value;
      if (!table || !isFileSource(table) || columnEdit.saving || !column?.name) return;
      tableEdit.open = false;
      pkEdit.open = false;
      columnEdit.name = column.name;
      columnEdit.alias = column.alias === column.name ? "" : (column.alias || "");
      columnEdit.description = column.description || "";
      columnEdit.error = "";
    }

    function cancelColumnEdit() {
      if (columnEdit.saving) return;
      columnEdit.name = "";
      columnEdit.error = "";
    }

    async function saveColumnEdit() {
      const table = selectedTable.value;
      if (!table || !columnEdit.name || columnEdit.saving) return;
      columnEdit.saving = true;
      columnEdit.error = "";
      try {
        await ensureSession();
        await dgRequest(`/v1/data-access/sources/${table.sourceId}/tables/${encodeURIComponent(table.tableName)}/columns/${encodeURIComponent(columnEdit.name)}?project_id=${dgSession.projectId}`, {
          method: "PUT",
          body: JSON.stringify({
            display_name: String(columnEdit.alias || "").trim(),
            semantic_description: String(columnEdit.description || "").trim(),
          }),
        });
        notify?.({ kind: "success", text: t("dgov.source.columnSaved") });
        columnEdit.name = "";
        const key = table.key;
        await loadData();
        selectedTableKey.value = key;
      } catch (err) {
        columnEdit.error = t("dgov.source.updateFailed", { error: err?.message || String(err) });
      } finally {
        columnEdit.saving = false;
      }
    }

    function buildTables(tables, source) {
      return (tables || []).map((table) => {
        const columns = (table.columns || []).map((column) => ({
          name: column.name || "",
          alias: column.display_name || column.semantic_name || column.comment || column.name || "",
          type: column.type || column.data_type || "",
          primaryKey: Boolean(column.primary_key),
          description: column.semantic_description || column.comment || "",
        }));
        return {
          key: `${source.id}::${table.table_name}`,
          tableId: table.id,
          sourceId: source.id,
          sourceName: source.name,
          sourceType: source.type,
          tableName: table.table_name || "",
          schemaName: table.schema_name || source.config?.schema || "public",
          tableRef: table.table_ref || "",
          alias: table.table_comment || table.table_comment || "",
          rowCount: table.row_count !== undefined && table.row_count !== null ? table.row_count : null,
          primaryKey: Array.isArray(table.primary_key) ? table.primary_key : [],
          columns,
        };
      });
    }

    async function loadData() {
      if (loading.value) return;
      loading.value = true;
      error.value = "";
      try {
        await ensureSession();
        const pid = dgSession.projectId;
        const [sources, scope, changesPayload, connectorPayload] = await Promise.all([
          dgGet(`/v1/data-access/sources?project_id=${pid}`),
          dgGet(`/v1/data-access/modeling-scope?project_id=${pid}`).catch(() => null),
          dgGet(`/v1/data-access/changes?project_id=${pid}`).catch(() => null),
          dgGet(`/v1/data-access/connectors?project_id=${pid}`).catch(() => null),
        ]);
        const sourceList = Array.isArray(sources?.sources) ? sources.sources : [];
        const tablesBySource = await Promise.all(sourceList.map((source) =>
          dgGet(`/v1/data-access/sources/${source.id}/tables?project_id=${pid}`)
            .then((payload) => buildTables(payload?.tables, source))
            .catch(() => []),
        ));
        const nextGroups = sourceList.map((source, index) => {
          const tables = tablesBySource[index] || [];
          const fields = tables.reduce((sum, table) => sum + table.columns.length, 0);
          return {
            id: Number(source.id),
            name: source.name || `数据源 ${source.id}`,
            type: source.type || "",
            typeLabel: typeLabel(source.type),
            description: source.description || source.config?.description || "",
            status: source.status || "connected",
            tableCount: tables.length,
            fieldCount: fields,
            tables,
          };
        });
        groups.value = nextGroups;
        if (!openSources.value.size && nextGroups.length) {
          openSources.value = new Set(nextGroups.map((group) => group.id));
        }

        const excluded = new Set();
        const scopeRows = Array.isArray(scope?.items) ? scope.items : [];
        const tableRows = scopeRows.filter((item) => !item?.target_type || item.target_type === "table");
        let includedCount = 0;
        for (const item of tableRows) {
          const state = item?.effective_state || item?.direct_state;
          if (state === "exclude") {
            const key = `${item.datasource_id}::${item.table_name}`;
            excluded.add(key);
          } else if (state === "include" || !state) {
            includedCount += 1;
          }
        }
        excludedTableKeys.value = excluded;
        scopeRevision.value = scope?.revision ?? null;
        scopeSummary.value = {
          included: includedCount || allTables.value.length,
          excluded: excluded.size,
        };

        const changeList = Array.isArray(changesPayload?.changes) ? changesPayload.changes : [];
        changes.value = changeList;
        const pendingKeys = new Set();
        for (const change of changeList) {
          const datasourceId = change.datasource_id ?? change.datasourceId;
          const tableName = change.table_name || change.tableName;
          if (datasourceId && tableName) pendingKeys.add(`${datasourceId}::${tableName}`);
        }
        changedTableKeys.value = pendingKeys;

        const connectorList = Array.isArray(connectorPayload?.connectors) ? connectorPayload.connectors : [];
        connectors.value = connectorList.filter((item) =>
          item && item.type && !["csv", "json", "jsonl", "excel", "file"].includes(item.type),
        );

        const key = selectedTableKey.value;
        if (key && !allTables.value.some((table) => table.key === key)) selectedTableKey.value = "";
        loadedOnce.value = true;
        if (selectedTableKey.value) void loadTablePreview(selectedTableKey.value);
      } catch (err) {
        error.value = err?.message || String(err);
      } finally {
        loading.value = false;
      }
    }

    function reload() {
      void loadData();
    }

    function openModal(kind, title) {
      modal.open = true;
      modal.kind = kind;
      modal.title = title;
      modal.loading = false;
      modal.error = "";
    }

    function closeModal() {
      if (createForm.testing || createForm.saving) return;
      stopQualityPolling();
      quality.running = false;
      modal.open = false;
      modal.kind = "";
      modal.title = "";
      modal.loading = false;
      modal.error = "";
    }

    async function openPolicy() {
      openModal("policy", t("dgov.source.modalPolicyTitle"));
      modal.loading = true;
      try {
        await ensureSession();
        const payload = await dgGet(`/v1/projects/${dgSession.projectId}/source-change-policy`);
        policy.value = payload?.policy || payload || null;
      } catch (err) {
        modal.error = t("dgov.source.policyFailed", { error: err?.message || String(err) });
      } finally {
        modal.loading = false;
      }
    }

    async function openChanges() {
      openModal("changes", t("dgov.source.modalChangesTitle"));
      modal.loading = true;
      try {
        await ensureSession();
        const payload = await dgGet(`/v1/data-access/changes?project_id=${dgSession.projectId}`);
        changes.value = Array.isArray(payload?.changes) ? payload.changes : [];
      } catch (err) {
        modal.error = t("dgov.source.changesFailed", { error: err?.message || String(err) });
      } finally {
        modal.loading = false;
      }
    }

    async function openScope() {
      openModal("scope", t("dgov.source.modalScopeTitle"));
      modal.loading = true;
      try {
        await ensureSession();
        const scope = await dgGet(`/v1/data-access/modeling-scope?project_id=${dgSession.projectId}`);
        scopeRevision.value = scope?.revision ?? scopeRevision.value;
        const items = Array.isArray(scope?.items) ? scope.items : [];
        const tableItems = items.filter((item) => !item?.target_type || item.target_type === "table");
        const excluded = tableItems.filter((item) => item?.effective_state === "exclude" || item?.direct_state === "exclude").length;
        scopeSummary.value = { included: Math.max(0, tableItems.length - excluded), excluded };
        scopeItems.value = tableItems
          .map((item, index) => ({
            key: `${item?.datasource_id ?? ""}::${item?.table_name || item?.target_key || index}`,
            datasourceId: item?.datasource_id ?? "",
            sourceName: groups.value.find((group) => Number(group.id) === Number(item?.datasource_id))?.name || "",
            tableName: item?.table_name || item?.target_name || item?.target_key || "—",
            tableSchemaId: item?.table_schema_id ?? item?.table_id ?? item?.tableSchemaId ?? null,
            directState: item?.direct_state || "",
            state: item?.effective_state || item?.direct_state || "include",
            reason: item?.reason || item?.decision_reason || "",
          }));
      } catch (err) {
        modal.error = t("dgov.source.scopeFailed", { error: err?.message || String(err) });
      } finally {
        modal.loading = false;
      }
    }

    async function toggleScopeItem(item) {
      if (!item || scopeSaving.value) return;
      const nextState = item.state === "exclude" ? "inherit" : "exclude";
      const change = {
        target_type: "table",
        datasource_id: Number(item.datasourceId),
        table_name: item.tableName,
        direct_state: nextState,
      };
      if (item.tableSchemaId) change.table_schema_id = Number(item.tableSchemaId);
      const requestBody = {
        expected_revision: Number(scopeRevision.value || 0),
        changes: [change],
      };
      scopeSaving.value = true;
      modal.error = "";
      try {
        await ensureSession();
        const pid = dgSession.projectId;
        const impact = await dgRequest(`/v1/data-access/modeling-scope/impact?project_id=${pid}`, {
          method: "POST",
          body: JSON.stringify(requestBody),
        });
        const feedback = impact?.feedback || {};
        const applyChange = async () => {
          await ensureSession();
          const body = { ...requestBody, impact_hash: impact?.impact_hash || undefined };
          if (feedback.disposition === "needs_decision") {
            body.decision = "apply_with_pending";
            body.decision_ref = impact?.decision_ref;
          }
          await dgRequest(`/v1/data-access/modeling-scope?project_id=${pid}`, {
            method: "PATCH",
            body: JSON.stringify(body),
          });
          notify?.({
            kind: "success",
            text: t(nextState === "exclude" ? "dgov.source.scopeExcludeDone" : "dgov.source.scopeIncludeDone", { name: item.tableName }),
          });
          await loadData();
          await openScope();
        };
        if (feedback.disposition === "needs_decision") {
          confirmBox.open = true;
          confirmBox.title = t("dgov.source.scopeDecisionTitle");
          confirmBox.message = t("dgov.source.scopeDecisionConfirm", {
            name: item.tableName,
            message: feedback.message || "",
          });
          confirmBox.confirmText = t("dgov.source.scopeDecisionAction");
          confirmBox.danger = nextState === "exclude";
          confirmBox.running = false;
          confirmBox.error = "";
          confirmBox.run = async () => {
            await applyChange();
            confirmBox.open = false;
            confirmBox.run = null;
          };
        } else {
          await applyChange();
        }
      } catch (err) {
        const detail = err?.data?.detail || err?.detail || null;
        const message = detail?.message || detail?.feedback?.message || err?.message || String(err);
        modal.error = t("dgov.source.scopeUpdateFailed", { error: message });
        if (confirmBox.open) confirmBox.error = t("dgov.source.scopeUpdateFailed", { error: message });
      } finally {
        scopeSaving.value = false;
      }
    }
    const qualityDims = computed(() => {
      const scores = quality.report?.dimension_scores || {};
      return QUALITY_DIMENSIONS.map((dim) => {
        const raw = scores[dim.key];
        const value = raw === null || raw === undefined || Number.isNaN(Number(raw)) ? null : Number(raw);
        return {
          key: dim.key,
          label: dim.label,
          value,
          percent: value === null ? 0 : Math.max(0, Math.min(100, value)),
          tone: value === null ? "unknown" : value >= 90 ? "good" : value >= 70 ? "warn" : "bad",
        };
      });
    });
    const qualityScore = computed(() => {
      const report = quality.report;
      if (!report) return null;
      if (report.overall_score !== null && report.overall_score !== undefined) return Number(report.overall_score);
      return null;
    });
    const qualityLevel = computed(() => quality.report?.quality_level || quality.report?.summary?.quality_status || "");
    const qualityLevelLabel = computed(() => {
      const level = String(qualityLevel.value || "").toLowerCase();
      return QUALITY_LEVELS[level] || level || "—";
    });
    const qualityFindings = computed(() => quality.findings || []);

    function stopQualityPolling() {
      if (qualityPollTimer) {
        clearTimeout(qualityPollTimer);
        qualityPollTimer = null;
      }
    }

    async function fetchQualitySnapshot(sourceId) {
      const pid = dgSession.projectId;
      const [report, findingsPayload, summaryPayload] = await Promise.all([
        dgGet(`/v1/quality/reports/latest?project_id=${pid}&datasource_id=${sourceId}`).catch(() => null),
        dgGet(`/v1/quality/findings?project_id=${pid}&datasource_id=${sourceId}&limit=50`).catch(() => null),
        dgGet(`/v1/quality/findings/summary?project_id=${pid}`).catch(() => null),
      ]);
      quality.report = report && typeof report === "object" && report.report_id ? report : null;
      quality.findings = Array.isArray(findingsPayload?.items)
        ? findingsPayload.items.filter((item) => !["passed", "resolved", "ignored", "dismissed"].includes(String(item?.status || "").toLowerCase()))
        : [];
      quality.summary = summaryPayload || null;
    }

    async function loadQualitySnapshot(sourceId) {
      quality.loading = true;
      quality.error = "";
      try {
        await ensureSession();
        await fetchQualitySnapshot(sourceId);
      } catch (err) {
        quality.error = err?.message || String(err);
      } finally {
        quality.loading = false;
      }
    }

    async function openQuality() {
      const source = activeSource.value;
      const sourceId = Number(source?.id || 0);
      if (!sourceId) {
        notify?.({ kind: "warning", text: t("dgov.source.qualitySourceRequired") });
        return;
      }
      stopQualityPolling();
      quality.sourceId = sourceId;
      quality.sourceName = source?.name || "";
      quality.report = null;
      quality.findings = [];
      quality.summary = null;
      quality.runId = "";
      quality.runStatus = "";
      quality.message = "";
      quality.error = "";
      openModal("quality", t("dgov.source.modalQualityTitle"));
      await loadQualitySnapshot(sourceId);
    }

    async function pollQualityRun(runId, attempt = 0) {
      try {
        await ensureSession();
        const run = await dgGet(`/v1/quality/runs/${encodeURIComponent(runId)}`);
        const status = String(run?.status || "").toLowerCase();
        quality.runStatus = status;
        if (["completed", "succeeded", "success"].includes(status)) {
          quality.running = false;
          quality.message = t("dgov.source.qualityRunDone");
          await loadQualitySnapshot(quality.sourceId);
          return;
        }
        if (["failed", "cancelled", "canceled", "error"].includes(status)) {
          quality.running = false;
          quality.error = t("dgov.source.qualityRunFailed", { error: run?.error_message || run?.message || status });
          await loadQualitySnapshot(quality.sourceId);
          return;
        }
      } catch (err) {
        quality.error = t("dgov.source.qualityRunFailed", { error: err?.message || String(err) });
      }
      if (attempt < 16) {
        qualityPollTimer = setTimeout(() => {
          qualityPollTimer = null;
          void pollQualityRun(runId, attempt + 1);
        }, 1500);
      } else {
        quality.running = false;
        quality.message = t("dgov.source.qualityRunPending");
      }
    }

    async function runQuality() {
      if (quality.running || !quality.sourceId) return;
      quality.running = true;
      quality.error = "";
      quality.message = "";
      try {
        await ensureSession();
        const started = await dgRequest("/v1/quality/runs/start", {
          method: "POST",
          body: JSON.stringify({
            project_id: dgSession.projectId,
            datasource_id: Number(quality.sourceId),
            scan_scope: "full",
            check_keys: [],
            enable_ai_summary: true,
          }),
        });
        quality.runId = started?.run_id || started?.id || "";
        quality.runStatus = String(started?.status || "queued");
        quality.message = t("dgov.source.qualityRunStarted");
        if (quality.runId) {
          stopQualityPolling();
          qualityPollTimer = setTimeout(() => {
            qualityPollTimer = null;
            void pollQualityRun(quality.runId);
          }, 1200);
        } else {
          quality.running = false;
        }
      } catch (err) {
        quality.running = false;
        quality.error = t("dgov.source.qualityRunFailed", { error: err?.message || String(err) });
      }
    }

    function qualityFindingStatus(status) {
      const key = String(status || "").toLowerCase();
      const map = { open: "待处理", confirmed: "已确认", acknowledged: "已确认", resolved: "已处理", fixed: "已处理", ignored: "已忽略", dismissed: "已忽略" };
      return map[key] || status || "待处理";
    }

    function qualitySeverityLabel(severity) {
      const key = String(severity || "").toLowerCase();
      const map = { critical: "严重", high: "高", medium: "中", low: "低", info: "提示" };
      return map[key] || severity || "";
    }

    function uploadNotice() {
      notify?.({ kind: "info", text: t("dgov.source.uploadNotice") });
    }

    function canRecognizeStructure(group) {
      const type = String(group?.type || "").toLowerCase();
      return Boolean(type) && !FILE_SOURCE_TYPES.has(type) && type !== "staging" && !type.startsWith("knowledge") && type !== "document_source";
    }

    async function scanSourceChanges(group) {
      if (!group?.id || scanningIds.value.has(group.id)) return;
      const next = new Set(scanningIds.value);
      next.add(group.id);
      scanningIds.value = next;
      try {
        await ensureSession();
        const result = await dgRequest(`/v1/data-access/schema-drift/scan?project_id=${dgSession.projectId}&datasource_id=${group.id}&force=true&trigger=manual`, { method: "POST" });
        const detected = Number(result?.detected_changes ?? result?.total_detected_changes ?? 0) || 0;
        const added = Number(result?.new_changes ?? result?.total_new_changes ?? 0) || 0;
        notify?.({ kind: "success", text: t("dgov.source.scanDone", { detected, added }) });
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.source.scanFailed", { error: err?.message || String(err) }) });
      } finally {
        const rest = new Set(scanningIds.value);
        rest.delete(group.id);
        scanningIds.value = rest;
      }
    }

    async function recognizeSource(group) {
      if (!group?.id || recognizingIds.value.has(group.id)) return;
      const next = new Set(recognizingIds.value);
      next.add(group.id);
      recognizingIds.value = next;
      try {
        await ensureSession();
        await dgRequest(`/v1/data-access/sources/${group.id}/recognize-structure?project_id=${dgSession.projectId}`, { method: "POST" });
        notify?.({ kind: "success", text: t("dgov.source.recognizeDone") });
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.source.recognizeFailed", { error: err?.message || String(err) }) });
      } finally {
        const rest = new Set(recognizingIds.value);
        rest.delete(group.id);
        recognizingIds.value = rest;
      }
    }

    function openEditSource(group) {
      if (!group?.id) return;
      editForm.id = Number(group.id);
      editForm.name = group.name || "";
      editForm.description = group.description || "";
      editForm.message = "";
      editForm.saving = false;
      openModal("editSource", t("dgov.source.editTitle"));
    }

    async function submitEditSource() {
      if (editForm.saving || !editForm.id) return;
      const name = String(editForm.name || "").trim();
      if (!name) {
        editForm.message = t("dgov.source.nameRequired");
        return;
      }
      editForm.saving = true;
      editForm.message = "";
      try {
        await ensureSession();
        await dgRequest(`/v1/data-access/sources/${editForm.id}?project_id=${dgSession.projectId}`, {
          method: "PUT",
          body: JSON.stringify({
            name,
            description: String(editForm.description || "").trim(),
          }),
        });
        notify?.({ kind: "success", text: t("dgov.source.editSuccess") });
        modal.open = false;
        modal.kind = "";
        await loadData();
      } catch (err) {
        editForm.message = t("dgov.source.editFailed", { error: err?.message || String(err) });
      } finally {
        editForm.saving = false;
      }
    }

    function closeConfirm() {
      if (confirmBox.running) return;
      confirmBox.open = false;
      confirmBox.error = "";
      confirmBox.run = null;
    }

    function enterBatchMode() {
      tableEdit.open = false;
      columnEdit.name = "";
      batchSelected.value = new Set();
      batchMode.value = true;
    }

    function exitBatchMode() {
      if (confirmBox.running) return;
      batchMode.value = false;
      batchSelected.value = new Set();
    }

    function toggleBatchSelect(id) {
      const next = new Set(batchSelected.value);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      batchSelected.value = next;
    }

    function askBatchDelete() {
      const ids = [...batchSelected.value].map(Number).filter(Boolean);
      if (!ids.length) {
        notify?.({ kind: "warning", text: t("dgov.source.batchDeleteEmpty") });
        return;
      }
      const names = groups.value
        .filter((group) => ids.includes(Number(group.id)))
        .map((group) => group.name || `数据源 ${group.id}`)
        .join("、");
      confirmBox.open = true;
      confirmBox.title = t("dgov.source.batchDeleteTitle");
      confirmBox.message = t("dgov.source.batchDeleteConfirm", { count: ids.length, names });
      confirmBox.confirmText = t("dgov.source.batchDeleteAction");
      confirmBox.danger = true;
      confirmBox.running = false;
      confirmBox.error = "";
      confirmBox.run = async () => {
        await ensureSession();
        const pid = dgSession.projectId;
        await dgRequest(`/v1/data-access/sources/batch-delete?project_id=${pid}`, {
          method: "POST",
          body: JSON.stringify({ datasource_ids: ids, purge_files: true }),
        });
        const nextOpen = new Set(openSources.value);
        ids.forEach((id) => nextOpen.delete(id));
        openSources.value = nextOpen;
        const selected = allTables.value.find((table) => table.key === selectedTableKey.value);
        if (selected && ids.includes(Number(selected.sourceId))) {
          selectedTableKey.value = "";
          resetDetailEdits();
        }
        batchMode.value = false;
        batchSelected.value = new Set();
        notify?.({ kind: "success", text: t("dgov.source.batchDeleteSuccess", { count: ids.length }) });
        await loadData();
      };
    }

    function askDeleteSource(group) {
      if (!group?.id) return;
      confirmBox.open = true;
      confirmBox.title = t("dgov.source.deleteTitle");
      confirmBox.message = t("dgov.source.deleteConfirm", {
        name: group.name || `数据源 ${group.id}`,
        tables: group.tableCount || 0,
      });
      confirmBox.confirmText = t("dgov.source.deleteAction");
      confirmBox.danger = true;
      confirmBox.running = false;
      confirmBox.error = "";
      confirmBox.run = async () => {
        await ensureSession();
        const pid = dgSession.projectId;
        await dgRequest(`/v1/data-access/sources/${group.id}?project_id=${pid}&purge_files=true`, {
          method: "DELETE",
        });
        const nextOpen = new Set(openSources.value);
        nextOpen.delete(group.id);
        openSources.value = nextOpen;
        const selected = allTables.value.find((table) => table.key === selectedTableKey.value);
        if (selected && Number(selected.sourceId) === Number(group.id)) selectedTableKey.value = "";
        notify?.({ kind: "success", text: t("dgov.source.deleteSuccess", { name: group.name || group.id }) });
        await loadData();
      };
    }

    async function runConfirm() {
      if (confirmBox.running || typeof confirmBox.run !== "function") return;
      confirmBox.running = true;
      confirmBox.error = "";
      try {
        await confirmBox.run();
        confirmBox.open = false;
        confirmBox.run = null;
      } catch (err) {
        confirmBox.error = t("dgov.source.actionFailed", { error: err?.message || String(err) });
      } finally {
        confirmBox.running = false;
      }
    }

    function onKeydown(event) {
      if (event.key !== "Escape") return;
      if (confirmBox.open) closeConfirm();
      else if (modal.open) closeModal();
    }

    function openCreate() {
      openModal("create", t("dgov.source.createTitle"));
      if (!connectors.value.length) void loadConnectors();
      createForm.message = "";
      createForm.messageTone = "";
    }

    async function loadConnectors() {
      try {
        await ensureSession();
        const payload = await dgGet(`/v1/data-access/connectors?project_id=${dgSession.projectId}`);
        const list = Array.isArray(payload?.connectors) ? payload.connectors : [];
        connectors.value = list.filter((item) =>
          item && item.type && !["csv", "json", "jsonl", "excel", "file"].includes(item.type),
        );
      } catch {
        // Fall back to the built-in relational connector types.
      }
    }

    function syncDefaultPort() {
      const port = DEFAULT_PORTS[createForm.type];
      if (port) createForm.port = port;
    }

    function buildConfig() {
      const port = Number(createForm.port || DEFAULT_PORTS[createForm.type] || 0);
      return {
        name: String(createForm.name || "").trim(),
        host: String(createForm.host || "").trim(),
        port,
        database: String(createForm.database || "").trim(),
        schema: String(createForm.schema || "").trim(),
        username: String(createForm.username || "").trim(),
        user: String(createForm.username || "").trim(),
        password: String(createForm.password || ""),
        charset: "utf8mb4",
        connect_timeout: 15,
        timeout: 30,
      };
    }

    function validateCreate() {
      if (!String(createForm.name || "").trim()) {
        notify?.({ kind: "warning", text: t("dgov.source.nameRequired") });
        return false;
      }
      if (!String(createForm.host || "").trim() || !createForm.port || !String(createForm.database || "").trim() || !String(createForm.username || "").trim()) {
        notify?.({ kind: "warning", text: t("dgov.source.connectionRequired") });
        return false;
      }
      return true;
    }

    async function testConnection() {
      if (createForm.testing) return;
      if (!String(createForm.host || "").trim() || !createForm.port) {
        notify?.({ kind: "warning", text: t("dgov.source.connectionRequired") });
        return;
      }
      createForm.testing = true;
      createForm.message = "";
      createForm.messageTone = "";
      try {
        await ensureSession();
        const result = await dgRequest("/v1/data-access/sources/test-database-connection", {
          method: "POST",
          body: JSON.stringify({
            project_id: dgSession.projectId,
            connector_type: createForm.type,
            config: buildConfig(),
          }),
        });
        if (result?.connected === false) {
          createForm.messageTone = "is-error";
          createForm.message = t("dgov.source.testFailed", { error: result?.message || "连接失败" });
        } else {
          createForm.messageTone = "is-ok";
          createForm.message = t("dgov.source.testSuccess", { ms: result?.elapsed_ms ?? "-" });
        }
      } catch (err) {
        createForm.messageTone = "is-error";
        createForm.message = t("dgov.source.testFailed", { error: err?.message || String(err) });
      } finally {
        createForm.testing = false;
      }
    }

    async function createSource() {
      if (createForm.saving || !validateCreate()) return;
      createForm.saving = true;
      createForm.message = "";
      try {
        await ensureSession();
        const config = buildConfig();
        await dgRequest(`/v1/data-access/sources?project_id=${dgSession.projectId}`, {
          method: "POST",
          body: JSON.stringify({
            name: String(createForm.name || "").trim(),
            type: createForm.type,
            description: "",
            tags: [],
            host: config.host,
            port: config.port,
            database: config.database,
            schema: config.schema,
            username: config.username,
            user: config.user,
            password: config.password,
            config,
          }),
        });
        notify?.({ kind: "success", text: t("dgov.source.createSuccess") });
        createForm.name = "";
        createForm.message = "";
        modal.open = false;
        modal.kind = "";
        await loadData();
        openSources.value = new Set(groups.value.map((group) => group.id));
      } catch (err) {
        createForm.messageTone = "is-error";
        createForm.message = t("dgov.source.createFailed", { error: err?.message || String(err) });
      } finally {
        createForm.saving = false;
      }
    }

    function onKeydown(event) {
      if (event.key !== "Escape") return;
      if (confirmBox.open) closeConfirm();
      else if (modal.open) closeModal();
    }

    onMounted(() => {
      void loadData();
      window.addEventListener("keydown", onKeydown);
      listenersAttached = true;
    });

    onBeforeUnmount(() => {
      if (listenersAttached) window.removeEventListener("keydown", onKeydown);
      stopQualityPolling();
    });

    return {
      t,
      loading,
      loadedOnce,
      error,
      groups,
      query,
      sourceFilter,
      statusFilter,
      onlyModeled,
      onlyChanged,
      filteredGroups,
      sourceOptions,
      activeSource,
      graphTables,
      graphNodes,
      selectedTableKey,
      selectedTable,
      GRAPH_W,
      GRAPH_H,
      haloR,
      centerTitleY,
      centerW,
      ringRx,
      ringRy,
      isSourceOpen,
      toggleSource,
      selectTable,
      clearSelection,
      reload,
      modal,
      policy,
      changes,
      scopeRevision,
      scopeSummary,
      scopeItems,
      scopeSaving,
      toggleScopeItem,
      preview,
      previewCell,
      loadTablePreview,
      scanningIds,
      recognizingIds,
      canRecognizeStructure,
      scanSourceChanges,
      recognizeSource,
      closeModal,
      openPolicy,
      openChanges,
      openScope,
      openQuality,
      quality,
      qualityDims,
      qualityScore,
      qualityLevelLabel,
      qualityFindings,
      runQuality,
      qualityFindingStatus,
      qualitySeverityLabel,
      uploadNotice,
      openCreate,
      connectorOptions,
      createForm,
      syncDefaultPort,
      testConnection,
      createSource,
      tableEdit,
      columnEdit,
      pkEdit,
      startPkEdit,
      togglePkColumn,
      cancelPkEdit,
      savePkEdit,
      isFileSource,
      startTableEdit,
      cancelTableEdit,
      saveTableEdit,
      startColumnEdit,
      cancelColumnEdit,
      saveColumnEdit,
      editForm,
      openEditSource,
      submitEditSource,
      confirmBox,
      askDeleteSource,
      closeConfirm,
      runConfirm,
      batchMode,
      batchSelected,
      enterBatchMode,
      exitBatchMode,
      toggleBatchSelect,
      askBatchDelete,
    };
  },
});
