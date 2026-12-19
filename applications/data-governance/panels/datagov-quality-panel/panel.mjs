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

const STATUS_LABELS = {
  open: "待处理",
  pending: "待处理",
  new: "待处理",
  acknowledged: "已确认",
  confirmed: "已确认",
  resolved: "已处理",
  fixed: "已处理",
  ignored: "已忽略",
  dismissed: "已忽略",
  passed: "已通过",
};

await mountPanel({
  setup() {
    const { instance, t, notify } = usePanelContext();
    const values = instance.state.values;
    const selectedDatasourceId = computed({
      get: () => values.value.selectedDatasourceId || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.selectedDatasourceId || "") !== next) instance.state.set("selectedDatasourceId", next);
      },
    });
    const selectedFindingId = computed({
      get: () => values.value.selectedFindingId || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.selectedFindingId || "") !== next) instance.state.set("selectedFindingId", next);
      },
    });

    const scopeTable = computed({
      get: () => values.value.scopeTable || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.scopeTable || "") !== next) instance.state.set("scopeTable", next);
      },
    });

    const loading = ref(false);
    const loadedOnce = ref(false);
    const error = ref("");
    const running = ref(false);
    const sources = ref([]);
    const findings = ref([]);
    const summary = ref({ open_count: 0, blocking_count: 0, by_datasource: {} });
    const updating = ref(false);
    const statusNote = ref("");
    const revision = reactive({
      open: false,
      loading: false,
      saving: false,
      error: "",
      success: "",
      ontologyId: 0,
      className: "",
      classNameLabel: "",
      attrName: "",
      attrAlias: "",
      current: "",
      suggestion: "",
      rawAttr: null,
    });
    let refreshTimer = null;
    const ISSUE_KIND_LABELS = {
      blank_relationship_key: "关系连接字段缺失",
      functional_dependency_violation: "函数依赖冲突",
      duplicate_primary_key: "主键重复",
      duplicate_key: "键值重复",
      missing_value: "必填值缺失",
      invalid_format: "格式不合法",
      orphan_reference: "引用缺失",
      relationship_integrity: "关联完整性缺失",
    };
    const DIMENSION_LABELS = {
      consistency: "一致性",
      completeness: "完整性",
      accuracy: "准确性",
      uniqueness: "唯一性",
      validity: "有效性",
      timeliness: "及时性",
    };

    function sourceName(id) {
      const source = sources.value.find((item) => String(item.id) === String(id));
      return source?.name || (id ? `数据源 ${id}` : "");
    }

    function statusText(status) {
      const key = String(status || "open").toLowerCase();
      return STATUS_LABELS[key] || status || "待处理";
    }

    function normalizeFinding(item, index) {
      const sourceRef = item?.source_ref && typeof item.source_ref === "object" ? item.source_ref : {};
      const id = String(item?.id ?? item?.finding_id ?? item?.findingId ?? index);
      const issueKind = String(sourceRef.issue_kind || item?.issue_kind || item?.issue_type || "").trim();
      const dimension = String(sourceRef.dimension || item?.dimension || "").trim();
      const issueLabel = ISSUE_KIND_LABELS[issueKind] || issueKind || "数据质量问题";
      const dimensionLabel = DIMENSION_LABELS[dimension] || dimension || "";
      const description = item?.description || item?.detail || item?.message || item?.summary || "";
      const cause = item?.cause || item?.root_cause || "";
      const downstreamImpact = item?.downstream_impact || item?.impact || "";
      const recommendation = item?.recommendation || item?.suggestion || "";
      const title = item?.title || item?.rule_name || item?.rule?.name || issueLabel;
      const severity = item?.severity || item?.level || item?.severity_level || "";
      const rule = [dimensionLabel, issueLabel].filter(Boolean).join(" · ");
      const datasourceId = item?.datasource_id ?? item?.datasourceId ?? "";
      const tableName = item?.table_name || item?.tableName || item?.table || item?.object_name || "";
      const fieldName = item?.field_name || item?.column_name || item?.fieldName || item?.column || "";
      const status = item?.status || item?.disposition || "open";
      const locatorParts = [];
      if (tableName) locatorParts.push(tableName);
      if (fieldName) locatorParts.push(fieldName);
      if (sourceName(datasourceId)) locatorParts.push(sourceName(datasourceId));
      const affectedRows = Number(item?.affected_row_count ?? sourceRef.affected_row_count ?? 0) || 0;
      const affectedGroups = Number(item?.affected_count ?? sourceRef.affected_count ?? 0) || 0;
      const sampleValues = Array.isArray(sourceRef.sample_values) ? sourceRef.sample_values : Array.isArray(item?.sample_values) ? item.sample_values : [];
      const conflictExamples = Array.isArray(sourceRef.conflict_examples) ? sourceRef.conflict_examples : Array.isArray(item?.conflict_examples) ? item.conflict_examples : [];
      const sampleRows = Array.isArray(sourceRef.sample_rows) ? sourceRef.sample_rows : Array.isArray(item?.sample_rows) ? item.sample_rows : [];
      const evidenceLines = [];
      if (affectedRows || affectedGroups) {
        evidenceLines.push(`影响范围：${affectedRows || affectedGroups} 行${affectedGroups ? ` / ${affectedGroups} 组` : ""}`);
      }
      if (sampleValues.length) evidenceLines.push(`样本值：${sampleValues.slice(0, 12).join("、")}`);
      if (sampleRows.length) evidenceLines.push(`样本行号：${sampleRows.slice(0, 20).join("、")}`);
      if (conflictExamples.length) evidenceLines.push(`冲突示例：${JSON.stringify(conflictExamples.slice(0, 3))}`);
      if (item?.quality_run_id || sourceRef.quality_run_id) evidenceLines.push(`检查运行：${item?.quality_run_id || sourceRef.quality_run_id}`);
      if (dimensionLabel || issueKind) evidenceLines.push(`检查项：${[dimensionLabel, issueKind].filter(Boolean).join(" / ")}`);
      const evidenceText = evidenceLines.join("\n");
      return {
        id,
        raw: item,
        tableName,
        fieldName,
        issueKindCode: issueKind,
        title,
        description,
        cause,
        downstreamImpact,
        recommendation,
        severity,
        dimension: dimensionLabel,
        issueKind: issueLabel,
        rule,
        locator: locatorParts.join(" / "),
        status,
        statusLabel: statusText(status),
        affectedRows,
        affectedGroups,
        createdAt: item?.created_at || item?.first_detected_at || item?.discovered_at || item?.updated_at || "",
        evidenceText,
        metaLine: [tableName, fieldName, sourceName(datasourceId), dimensionLabel].filter(Boolean).join(" · ") || rule || "—",
        subtitle: [sourceName(datasourceId), statusText(status)].filter(Boolean).join(" · "),
      };
    }

    const filteredFindings = computed(() => {
      const ds = selectedDatasourceId.value;
      const table = String(scopeTable.value || "").trim().toLowerCase();
      return findings.value.filter((finding) => {
        if (ds && !(String(finding.raw?.datasource_id ?? finding.raw?.datasourceId ?? "") === String(ds) || !String(finding.raw?.datasource_id ?? finding.raw?.datasourceId ?? ""))) {
          return false;
        }
        if (table) {
          const raw = finding.raw || {};
          const tableName = String(raw.table_name || raw.tableName || raw.table || raw.object_name || "").trim().toLowerCase();
          if (tableName !== table) return false;
        }
        return true;
      });
    });

    const activeFinding = computed(() => {
      const id = selectedFindingId.value;
      if (!id) return null;
      return filteredFindings.value.find((finding) => finding.id === id) || null;
    });

    const openCount = computed(() => {
      const openItems = filteredFindings.value.filter((finding) => ["open", "pending", "new"].includes(String(finding.status || "").toLowerCase())).length;
      if (scopeTable.value || selectedDatasourceId.value) return openItems;
      return Math.max(Number(summary.value.open_count || 0), openItems);
    });

    const blockingCount = computed(() => {
      const blockingItems = filteredFindings.value.filter((finding) => ["critical", "blocker", "blocking", "high", "fatal"].some((word) => String(finding.severity || "").toLowerCase().includes(word))).length;
      if (scopeTable.value || selectedDatasourceId.value) return blockingItems;
      return Math.max(Number(summary.value.blocking_count || 0), blockingItems);
    });

    function clearScope() {
      scopeTable.value = "";
    }

    watch(
      () => [scopeTable.value, selectedDatasourceId.value],
      () => {
        const current = selectedFindingId.value;
        if (!current) return;
        if (!filteredFindings.value.some((finding) => finding.id === current)) {
          selectedFindingId.value = "";
        }
      },
    );

    function selectFinding(finding) {
      if (selectedFindingId.value !== finding.id) resetRevision();
      selectedFindingId.value = selectedFindingId.value === finding.id ? "" : finding.id;
    }

    function clearFinding() {
      resetRevision();
      selectedFindingId.value = "";
    }

    function resetRevision() {
      if (revision.saving) return;
      revision.open = false;
      revision.loading = false;
      revision.error = "";
      revision.success = "";
      revision.ontologyId = 0;
      revision.className = "";
      revision.classNameLabel = "";
      revision.attrName = "";
      revision.attrAlias = "";
      revision.current = "";
      revision.suggestion = "";
      revision.rawAttr = null;
    }

    function closeRevision() {
      if (revision.saving) return;
      revision.open = false;
      revision.error = "";
      revision.success = "";
    }

    function buildRevisionSuggestion(finding, attr) {
      const alias = attr?.alias || attr?.name_zh || attr?.attr_key || attr?.name || "";
      const current = String(attr?.description || "").trim();
      const recommendation = String(finding?.recommendation || "").trim();
      if (finding?.issueKindCode === "blank_relationship_key" || finding?.issueKindCode === "orphan_reference" || finding?.issueKindCode === "relationship_integrity") {
        const head = alias ? `${alias}：` : "";
        const ending = finding?.issueKindCode === "blank_relationship_key"
          ? "记录用于关联其他业务对象的编号；部分记录为空或可能尚未匹配到对应对象，使用前需核对并补齐。"
          : "记录用于关联其他业务对象的编号；存在未匹配到对应对象的记录，使用前需核对关联值。";
        return `${head}${ending}`;
      }
      if (current && recommendation) return `${current} ${recommendation}`;
      return current || recommendation || `${alias}字段的业务口径说明。`;
    }

    async function openRevision() {
      const finding = activeFinding.value;
      if (!finding || revision.loading) return;
      revision.open = true;
      revision.loading = true;
      revision.error = "";
      revision.success = "";
      try {
        await ensureSession();
        if (!finding.tableName || !finding.fieldName) {
          throw new Error(t("dgov.quality.revisionNeedLocator"));
        }
        const pid = session.projectId;
        const ontologyList = await dgRequest(`/v1/ontology/?project_id=${pid}`);
        const models = Array.isArray(ontologyList)
          ? ontologyList
          : Array.isArray(ontologyList?.ontologies)
            ? ontologyList.ontologies
            : Array.isArray(ontologyList?.items)
              ? ontologyList.items
              : [];
        const model = models.find((item) => item && item.id) || null;
        if (!model?.id) throw new Error(t("dgov.quality.revisionNoOntology"));
        const ontologyId = Number(model.id);
        const [detail, defsPayload] = await Promise.all([
          dgRequest(`/v1/ontology/${ontologyId}?project_id=${pid}`),
          dgRequest(`/v1/ontology/${ontologyId}/mapping-definitions?project_id=${pid}`),
        ]);
        const modelJson = detail?.model_json || detail?.model || detail?.data?.model_json || null;
        const defs = Array.isArray(defsPayload?.mapping_definitions)
          ? defsPayload.mapping_definitions
          : Array.isArray(defsPayload)
            ? defsPayload
            : Array.isArray(defsPayload?.data?.mapping_definitions)
              ? defsPayload.data.mapping_definitions
              : [];
        const matchesSource = (def) => {
          const sources = Array.isArray(def?.source_fields) && def.source_fields.length ? def.source_fields : [def?.source || {}];
          return sources.some((src) => src && src.table_name === finding.tableName && src.field_name === finding.fieldName);
        };
        const definition = defs.find((def) => matchesSource(def) && def?.target?.attribute_name && def?.target?.class_name);
        if (!definition) throw new Error(t("dgov.quality.revisionUnmapped"));
        const target = definition.target || {};
        const classes = Array.isArray(modelJson?.classes) ? modelJson.classes : [];
        const cls = classes.find((item) => (item.class_name || item.entity_key) === target.class_name || (item.class_name || item.entity_key) === target.entity_key);
        if (!cls) throw new Error(t("dgov.quality.revisionNoClass", { className: target.class_name || target.entity_key }));
        const attr = (cls.attributes || []).find((item) => (item.name || item.attr_key) === target.attribute_name);
        if (!attr) throw new Error(t("dgov.quality.revisionNoAttr", { attr: target.attribute_name }));
        revision.ontologyId = ontologyId;
        revision.className = cls.class_name || cls.entity_key || target.class_name;
        revision.classNameLabel = cls.class_alias || target.class_alias || revision.className;
        revision.attrName = attr.name || attr.attr_key || target.attribute_name;
        revision.attrAlias = attr.alias || attr.name_zh || target.attribute_alias || revision.attrName;
        revision.current = String(attr.description || "");
        revision.suggestion = buildRevisionSuggestion(finding, attr);
        revision.rawAttr = JSON.parse(JSON.stringify(attr));
      } catch (err) {
        revision.error = t("dgov.quality.revisionLoadFailed", { error: err?.message || String(err) });
      } finally {
        revision.loading = false;
      }
    }

    async function saveRevision() {
      const finding = activeFinding.value;
      if (!finding || revision.saving) return;
      const nextDescription = String(revision.suggestion || "").trim();
      if (!nextDescription) {
        revision.error = t("dgov.quality.revisionEmpty");
        return;
      }
      if (!revision.ontologyId || !revision.className || !revision.attrName || !revision.rawAttr) return;
      revision.saving = true;
      revision.error = "";
      revision.success = "";
      try {
        await ensureSession();
        const pid = session.projectId;
        const rawAttr = revision.rawAttr;
        const constraint = rawAttr.constraint_spec && typeof rawAttr.constraint_spec === "object"
          ? JSON.parse(JSON.stringify(rawAttr.constraint_spec))
          : {};
        const nullable = rawAttr.nullable !== false;
        if (constraint.null_policy && typeof constraint.null_policy === "object") constraint.null_policy.allowed = nullable;
        else constraint.null_policy = { allowed: nullable };
        await dgRequest(`/v1/ontology/${revision.ontologyId}/classes/${encodeURIComponent(revision.className)}/attributes/${encodeURIComponent(revision.attrName)}?project_id=${pid}`, {
          method: "PUT",
          body: JSON.stringify({
            name: revision.attrName,
            alias: rawAttr.alias || rawAttr.name_zh || revision.attrAlias || revision.attrName,
            type: rawAttr.type || rawAttr.data_type || "string",
            is_pk: Boolean(rawAttr.is_primary_key),
            nullable,
            constraint_spec: constraint,
            generation_spec: rawAttr.generation_spec && typeof rawAttr.generation_spec === "object" ? rawAttr.generation_spec : {},
            description: nextDescription,
            enabled: rawAttr.enabled !== false && rawAttr.enable !== false,
          }),
        });
        const detail = await dgRequest(`/v1/ontology/${revision.ontologyId}?project_id=${pid}`);
        const modelJson = detail?.model_json || detail?.model || detail?.data?.model_json || null;
        const cls = (modelJson?.classes || []).find((item) => (item.class_name || item.entity_key) === revision.className);
        const savedAttr = (cls?.attributes || []).find((item) => (item.name || item.attr_key) === revision.attrName);
        const savedDescription = String(savedAttr?.description || "");
        if (savedDescription !== nextDescription) {
          throw new Error(t("dgov.quality.revisionReadbackMismatch"));
        }
        revision.current = savedDescription;
        revision.rawAttr = JSON.parse(JSON.stringify(savedAttr));
        revision.success = t("dgov.quality.revisionSaved", {
          target: `${revision.classNameLabel}.${revision.attrAlias}`,
          description: savedDescription,
        });
        notify?.({ kind: "success", text: t("dgov.quality.revisionSavedNotice") });
      } catch (err) {
        revision.error = t("dgov.quality.revisionSaveFailed", { error: err?.message || String(err) });
      } finally {
        revision.saving = false;
      }
    }

    function isClosed(finding) {
      return ["acknowledged", "resolved", "ignored", "dismissed", "fixed"].includes(String(finding?.status || "").toLowerCase());
    }

    function explainFinding() {
      const finding = activeFinding.value;
      if (!finding) return;
      const text = t("dgov.quality.askAgentPrompt", {
        title: finding.title || "—",
        locator: finding.locator || "—",
        rule: finding.rule || "—",
        status: finding.statusLabel || "—",
        description: finding.description || "—",
        cause: finding.cause || "—",
        impact: finding.downstreamImpact || "—",
        recommendation: finding.recommendation || "—",
      });
      window.dispatchEvent(new CustomEvent("dgov:explain-finding", { detail: { findingId: finding.id, text } }));
      notify?.({ kind: "info", text: t("dgov.quality.askAgentSent") });
    }

    async function updateStatus(action) {
      const finding = activeFinding.value;
      if (!finding || updating.value) return;
      updating.value = true;
      try {
        await ensureSession();
        const payload = { status: action };
        const note = statusNote.value.trim();
        if (note) payload.note = note;
        await dgRequest(`/v1/quality/findings/${encodeURIComponent(finding.id)}/status?project_id=${session.projectId}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        notify?.({ kind: "success", text: t("dgov.quality.statusUpdated") });
        statusNote.value = "";
        await load();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.quality.statusUpdateFailed", { error: err?.message || String(err) }) });
      } finally {
        updating.value = false;
      }
    }

    function severityClass(finding) {
      const value = String(finding.severity || "").toLowerCase();
      if (["critical", "blocker", "blocking", "high", "fatal"].some((item) => value.includes(item))) return "is-high";
      if (["low", "info"].some((item) => value.includes(item))) return "is-low";
      return "is-medium";
    }

    async function loadSources() {
      try {
        const payload = await dgRequest(`/v1/data-access/sources?project_id=${session.projectId}`);
        const list = Array.isArray(payload?.sources) ? payload.sources : [];
        sources.value = list.map((item) => ({ id: Number(item.id), name: item.name || `数据源 ${item.id}` }));
      } catch {
        sources.value = [];
      }
    }

    async function loadFindings() {
      const ds = selectedDatasourceId.value;
      const query = [`project_id=${session.projectId}`, "limit=100"];
      if (ds) query.push(`datasource_id=${encodeURIComponent(ds)}`);
      const [findingsPayload, summaryPayload] = await Promise.all([
        dgRequest(`/v1/quality/findings?${query.join("&")}`),
        dgRequest(`/v1/quality/findings/summary?project_id=${session.projectId}`).catch(() => null),
      ]);
      const list = Array.isArray(findingsPayload?.items)
        ? findingsPayload.items
        : Array.isArray(findingsPayload?.findings)
          ? findingsPayload.findings
          : Array.isArray(findingsPayload)
            ? findingsPayload
            : [];
      findings.value = list.map(normalizeFinding);
      if (summaryPayload && typeof summaryPayload === "object") {
        summary.value = {
          open_count: Number(summaryPayload.open_count ?? summaryPayload.openCount ?? 0),
          blocking_count: Number(summaryPayload.blocking_count ?? summaryPayload.blockingCount ?? 0),
          by_datasource: summaryPayload.by_datasource || {},
        };
      }
      if (selectedFindingId.value && !filteredFindings.value.some((item) => item.id === selectedFindingId.value)) {
        resetRevision();
        selectedFindingId.value = "";
      }
    }

    async function load() {
      if (loading.value) return;
      loading.value = true;
      error.value = "";
      try {
        await ensureSession();
        if (!sources.value.length) await loadSources();
        await loadFindings();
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

    async function runCheck() {
      if (running.value) return;
      const ds = selectedDatasourceId.value || (sources.value[0] ? String(sources.value[0].id) : "");
      if (!ds) {
        notify?.({ kind: "warning", text: t("dgov.quality.sourceRequired") });
        return;
      }
      if (!selectedDatasourceId.value) selectedDatasourceId.value = String(ds);
      running.value = true;
      try {
        await ensureSession();
        await dgRequest("/v1/quality/runs/start", {
          method: "POST",
          body: JSON.stringify({
            project_id: session.projectId,
            datasource_id: Number(ds),
            scan_scope: "full",
            check_keys: [],
            enable_ai_summary: true,
          }),
        });
        notify?.({ kind: "success", text: t("dgov.quality.runStarted") });
        if (refreshTimer) clearTimeout(refreshTimer);
        refreshTimer = setTimeout(() => {
          refreshTimer = null;
          void load();
        }, 1800);
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.quality.runFailed", { error: err?.message || String(err) }) });
      } finally {
        running.value = false;
      }
    }

    watch(selectedDatasourceId, () => {
      if (!loadedOnce.value) return;
      void load();
    });

    onMounted(() => {
      void load();
    });

    onBeforeUnmount(() => {
      if (refreshTimer) clearTimeout(refreshTimer);
    });

    return {
      t,
      loading,
      loadedOnce,
      error,
      running,
      sources,
      filteredFindings,
      summary,
      openCount,
      blockingCount,
      selectedDatasourceId,
      scopeTable,
      clearScope,
      activeFinding,
      selectFinding,
      clearFinding,
      severityClass,
      isClosed,
      updating,
      statusNote,
      updateStatus,
      explainFinding,
      revision,
      openRevision,
      closeRevision,
      saveRevision,
      reload,
      runCheck,
    };
  },
});
