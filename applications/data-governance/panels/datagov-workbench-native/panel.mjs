import { computed, defineComponent, h, markRaw, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { mountPanel, usePanelContext, usePanelOutput } from "@ontomato/sdk/panel";

function menuIcon(paths) {
  return markRaw(defineComponent({
    name: "DgovMenuIcon",
    render() {
      return h("svg", {
        class: "dgov-menu-icon",
        viewBox: "0 0 20 20",
        width: 16,
        height: 16,
        fill: "none",
        stroke: "currentColor",
        "stroke-width": 1.6,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
        "aria-hidden": "true",
      }, paths.map((d) => h("path", { d })));
    },
  }));
}

const PROMPTS = {
  interview: "我想做一次建模业务需求访谈，请先了解业务背景、对象、流程和口径。",
  question: "我想从业务问题出发梳理本体，请先问我最关键的几个业务问题。",
  data: "我想根据现有数据源结构梳理本体，请先盘点可用的数据源和表。",
  ai: "请基于当前数据域的平台本体和已有依据生成或增量更新本体模型。",
  bySource: "请按当前数据源的表、列和外键关系，直接铺出本体对象、属性与关系。",
  manual: "我想手动建模，请打开画布并说明如何拖拽对象、属性和关系。",
  analysis: "请分析当前项目已接入的数据源、本体模型与质量问题，指出最需要优先处理的风险和下一步建议。",
  noData: "请基于当前项目已有依据做无数据建模：先梳理业务域、对象、属性与关系，保存为可继续核对的草稿。",
  report: "请基于当前项目的数据源、本体模型与质量检查结果生成一份治理报告，说明关键风险、影响范围和优先处理建议。",
  publish: "请检查当前本体模型是否满足发布条件，列出发布前仍需处理的风险、质量问题和修订建议。",
};

await mountPanel({
  setup() {
    const { instance, t, refreshObjects, refreshing } = usePanelContext();
    const draft = ref("");
    const resourceVisible = ref(true);
    const values = instance.state.values;
    const conversationOpen = computed({
      get: () => values.value.conversationOpen === true,
      set: (value) => {
        if (values.value.conversationOpen !== Boolean(value)) instance.state.set("conversationOpen", Boolean(value));
      },
    });
    const modelingOpen = computed({
      get: () => values.value.modelingOpen === true,
      set: (value) => {
        if (values.value.modelingOpen !== Boolean(value)) instance.state.set("modelingOpen", Boolean(value));
      },
    });
    const qualityOpen = computed({
      get: () => values.value.qualityOpen === true,
      set: (value) => {
        if (values.value.qualityOpen !== Boolean(value)) instance.state.set("qualityOpen", Boolean(value));
      },
    });
    const conversationSessionId = computed({
      get: () => values.value.conversationSessionId || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.conversationSessionId || "") !== next) instance.state.set("conversationSessionId", next);
      },
    });
    const conversationAgentId = computed({
      get: () => values.value.conversationAgentId || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.conversationAgentId || "") !== next) instance.state.set("conversationAgentId", next);
      },
    });
    const conversationDraft = computed({
      get: () => values.value.conversationDraft || "",
      set: (value) => {
        const next = value || "";
        if ((values.value.conversationDraft || "") !== next) instance.state.set("conversationDraft", next);
      },
    });
    const noticeText = ref("");
    let noticeTimer;
    const menuCounts = ref({ source: 0, semantics: 0 });
    const conversationSessions = ref([]);
    const conversationSearch = ref("");
    const conversationSearchOpen = ref(false);
    const preferredAgentId = ref("");
    const preview = ref(null);
    const previewSearch = ref("");
    const previewDomainFilter = ref("");
    const previewZoom = ref(1);
    const previewPanX = ref(0);
    const previewPanY = ref(0);
    const previewPanning = ref(false);
    const openPreviewDomains = ref(new Set());
    const previewSelectedClass = ref("");
    const previewDetailTab = ref("attributes");
    const previewLoading = ref(false);
    const PREVIEW_DOMAIN_COLORS = {
      organization: "#5b6ee1",
      customer_master: "#14b8a6",
      sales_process: "#f59e0b",
      product_catalog: "#a855f7",
      transaction: "#3b82f6",
      service: "#ef4444",
      __ungrouped__: "#94a3b8",
    };
    const PREVIEW_DOMAIN_FALLBACK = ["#6366f1", "#14b8a6", "#f97316", "#8b5cf6", "#0ea5e9", "#e11d48", "#64748b"];

    const busy = computed(() => Boolean(refreshing && refreshing.value));
    const objectTotal = usePanelOutput("catalog", "filteredCount");
    const selectedClass = computed(() => instance.state.values.value.selectedClass ?? null);
    const selectedObjectLabel = computed(() => {
      const selected = selectedClass.value;
      if (!selected) return "";
      return String(selected.label || selected.showName || selected.primaryKey || "");
    });
    const inspectorOpen = ref(Boolean(selectedClass.value?.primaryKey));
    watch(
      () => selectedClass.value?.primaryKey ?? "",
      (next, previous) => {
        if (next && next !== previous) inspectorOpen.value = true;
        if (!next) inspectorOpen.value = false;
      },
    );

    function openInspector() {
      if (selectedClass.value?.primaryKey) inspectorOpen.value = true;
    }
    function closeInspector() {
      inspectorOpen.value = false;
    }

    const MODULE_KEYS = ["ontology", "source", "semantics", "sync"];
    const navItems = [
      { key: "ontology", labelKey: "dgov.navOntology", icon: menuIcon(["M4.8 4.4a1.7 1.7 0 1 0 0 .1", "M15.2 4.4a1.7 1.7 0 1 0 0 .1", "M4.8 15.4a1.7 1.7 0 1 0 0 .1", "M15.2 15.4a1.7 1.7 0 1 0 0 .1", "M6.5 4.8h7M6.5 15.2h7M4.8 6.1v7.8M15.2 6.1v7.8"]) },
      { key: "source", labelKey: "dgov.navSource", countKey: "source", icon: menuIcon(["M3.4 5.2c0-1.3 3-2.4 6.6-2.4s6.6 1.1 6.6 2.4-3 2.4-6.6 2.4-6.6-1.1-6.6-2.4z", "M3.4 5.2v4.8c0 1.3 3 2.4 6.6 2.4s6.6-1.1 6.6-2.4V5.2", "M3.4 10v4.8c0 1.3 3 2.4 6.6 2.4s6.6-1.1 6.6-2.4V10"]) },
      { key: "semantics", labelKey: "dgov.navSemantics", countKey: "semantics", icon: menuIcon(["M3.2 15.5V8.3L9 4.8l5.8 3.5v7.2", "M3.2 15.5h13.6M7 15.5v-4.8h4v4.8"]) },
      { key: "sync", labelKey: "dgov.navSync", icon: menuIcon(["M3.4 7.2A7.3 7.3 0 0 1 15.7 4", "M16.6 12.8A7.3 7.3 0 0 1 4.3 16", "M15.7 1.6V4h-2.4M4.3 18.4V16h2.4"]) },
    ];
    const activeModule = computed({
      get: () => {
        const value = instance.state.values.value.module;
        return MODULE_KEYS.includes(value) ? value : "ontology";
      },
      set: (value) => {
        if (MODULE_KEYS.includes(value) && value !== activeModule.value) {
          instance.state.set("module", value);
        }
      },
    });
    function selectModule(key) {
      if (!MODULE_KEYS.includes(key)) return;
      activeModule.value = key;
    }

    function normalizePreviewKind(def) {
      const semantic = def?.semantic_mapping || {};
      const raw = String(semantic.mapping_type || def?.rule_mapping_type || "").toLowerCase();
      if (raw === "identity") return "identity";
      if (raw === "date_format" || raw === "date") return "date_format";
      if (raw === "type_cast" || raw === "cast") return "type_cast";
      return raw || "direct";
    }

    async function fetchOntologyPreview() {
      previewLoading.value = true;
      try {
        const headers = { "Content-Type": "application/json" };
        try {
          const tk = localStorage.getItem("data_agent_token");
          if (tk) headers.tk = tk;
        } catch {
          // storage may be unavailable
        }
        const sessionRes = await fetch("/api/datagov-session", { method: "POST", headers, body: "{}", credentials: "same-origin" });
        if (!sessionRes.ok) return;
        const sessionBody = await sessionRes.json();
        const token = sessionBody?.accessToken;
        const pid = Number(sessionBody?.projectId || 0);
        if (!token || !pid) return;
        const apiBase = "/apps/app-datagov-workbench/api";
        const auth = { Authorization: `Bearer ${token}`, Accept: "application/json" };
        const get = (path) => fetch(`${apiBase}${path}`, { headers: auth }).then((res) => (res.ok ? res.json() : null)).catch(() => null);
        const [projectRes, sourcesRes, modelsRes] = await Promise.all([
          get(`/v1/projects/${pid}`),
          get(`/v1/data-access/sources?project_id=${pid}`),
          get(`/v1/ontology/?project_id=${pid}`),
        ]);
        const models = Array.isArray(modelsRes?.data) ? modelsRes.data : Array.isArray(modelsRes) ? modelsRes : [];
        const latest = models.slice().sort((a, b) => Number(b.id || 0) - Number(a.id || 0))[0];
        const ontologyId = Number(latest?.id || 0);
        if (!ontologyId) return;
        const [modelRes, defsRes] = await Promise.all([
          get(`/v1/ontology/${ontologyId}?project_id=${pid}`),
          get(`/v1/ontology/${ontologyId}/mapping-definitions?project_id=${pid}`),
        ]);
        const modelPayload = modelRes?.data || modelRes || {};
        const graph = modelPayload.model_json || modelPayload.graph || modelPayload.model || modelPayload;
        const defs = defsRes?.data?.mapping_definitions || defsRes?.mapping_definitions || [];
        const sources = sourcesRes?.data?.sources || sourcesRes?.sources || [];
        const tablesBySource = await Promise.all(sources.map((source) => get(`/v1/data-access/sources/${source.id}/tables?project_id=${pid}`)));
        const allTables = tablesBySource.flatMap((res) => res?.data?.tables || res?.tables || []);
        const fieldKeys = new Set();
        const fieldOwner = new Map();
        for (const table of allTables) {
          for (const column of table.columns || []) {
            const key = `${table.id || table.table_name}::${column.name}`;
            fieldKeys.add(key);
          }
        }
        const coveredSourceFields = new Set();
        const targetAttrs = new Set();
        for (const def of defs) {
          if (def?.status === "ignored") continue;
          const allSources = Array.isArray(def.source_fields) && def.source_fields.length ? def.source_fields : [def.source];
          for (const source of allSources || []) {
            if (!source) continue;
            coveredSourceFields.add(`${source.table_name}::${source.field_name}`);
          }
          const target = def.target || {};
          const className = String(target.class_name || target.entity_key || "").trim();
          const attrName = String(target.attribute_name || "").trim();
          if (className && attrName) targetAttrs.add(`${className}::${attrName}`);
        }
        const modelClasses = Array.isArray(graph.classes) ? graph.classes : [];
        const modelDomains = Array.isArray(graph.domains) ? graph.domains : [];
        const modelRelations = Array.isArray(graph.relationships) ? graph.relationships : [];
        const domainDefs = modelDomains.map((domain, index) => ({
          key: String(domain.domain_key || domain.key || domain.id || "").trim(),
          name: domain.name_zh || domain.name || domain.domain_key || String(domain.id || ""),
          color: PREVIEW_DOMAIN_COLORS[String(domain.domain_key || domain.key || "")] || PREVIEW_DOMAIN_FALLBACK[index % PREVIEW_DOMAIN_FALLBACK.length],
        })).filter((domain) => domain.key);
        if (!domainDefs.some((domain) => domain.key === "__ungrouped__")) {
          domainDefs.push({ key: "__ungrouped__", name: "未分域对象", color: PREVIEW_DOMAIN_COLORS.__ungrouped__ });
        }
        const domainByKey = new Map(domainDefs.map((domain) => [domain.key, domain]));
        const attrIndex = new Map();
        for (const def of defs) {
          if (def?.status === "ignored") continue;
          const target = def.target || {};
          const className = String(target.class_name || target.entity_key || "").trim();
          const attrName = String(target.attribute_name || "").trim();
          if (!className || !attrName) continue;
          if (!attrIndex.has(`${className}::${attrName}`)) attrIndex.set(`${className}::${attrName}`, def);
        }
        const classes = modelClasses.map((cls) => {
          const className = cls.class_name || cls.entity_key || cls.id || "";
          const domainKey = String(cls.domain_key || cls.domain || "__ungrouped__");
          const domain = domainByKey.get(domainKey) || domainByKey.get("__ungrouped__");
          const attributes = (cls.attributes || []).map((attr) => {
            const name = attr.name || attr.attr_key || "";
            const system = Boolean(attr.generation_spec?.system_generated)
              || (attr.is_primary_key && name === "id" && Boolean(attr.source_field_refs?.identity_rule || attr.generation_spec));
            const def = attrIndex.get(`${className}::${name}`);
            const source = def?.source || def?.source_fields?.[0] || null;
            const kind = def ? normalizePreviewKind(def) : "";
            const kindLabels = { direct: "直接映射", identity: "身份映射", date_format: "日期格式", type_cast: "类型转换" };
            return {
              name,
              alias: attr.alias || attr.name_zh || name,
              type: attr.type || attr.data_type || "string",
              description: attr.description || attr.comment || "",
              state: system ? "system" : def ? "mapped" : "unmapped",
              system,
              sourceText: system ? "系统自动生成 · 无需映射" : def ? `${kindLabels[kind] || "直接映射"} · ${source?.table_name || ""}${source?.field_name ? "." + source.field_name : ""}` : "未映射",
              required: Boolean(attr.required || attr.nullable === false),
              primaryKey: Boolean(attr.is_primary_key || attr.name === "id"),
            };
          });
          const mappedCount = attributes.filter((attr) => attr.state !== "unmapped").length;
          return {
            className,
            alias: cls.class_alias || cls.name_zh || cls.class_name || className,
            locked: cls.locked === true || cls.is_locked === true,
            hint: typeof cls.hint === 'string' ? cls.hint : '',
            description: cls.description || "",
            domainKey: domain?.key || "__ungrouped__",
            domainName: domain?.name || "未分域对象",
            color: domain?.color || PREVIEW_DOMAIN_COLORS.__ungrouped__,
            attributes,
            mappedCount,
          };
        });
        const classByName = new Map(classes.map((cls) => [cls.className, cls]));
        const classKeyOf = (value) => {
          if (!value) return "";
          if (typeof value === "string") return value;
          return value.class_name || value.entity_key || value.className || value.id || "";
        };
        const relations = modelRelations.map((rel, index) => {
          const fromKey = classKeyOf(rel.from_class || rel.source_class || rel.source || rel.from || rel.subject || rel.tail);
          const toKey = classKeyOf(rel.to_class || rel.target_class || rel.target || rel.to || rel.object || rel.head);
          const from = classByName.get(fromKey);
          const to = classByName.get(toKey);
          return {
            key: String(rel.relationship_key || rel.id || index),
            from: fromKey,
            to: toKey,
            fromAlias: from?.alias || fromKey,
            toAlias: to?.alias || toKey,
            fromPosition: from ? from.attributes.find((attr) => attr.name === (rel.from_field || rel.source_field || ""))?.alias || "" : "",
            toPosition: to ? to.attributes.find((attr) => attr.name === (rel.to_field || rel.target_field || ""))?.alias || "" : "",
            label: rel.label || rel.name || rel.alias || rel.relation_name || rel.description || "关联关系",
            cardinality: rel.cardinality || rel.relation_type || "",
            valid: Boolean(from && to),
          };
        }).filter((relation) => relation.valid);
        const domainOrder = domainDefs.filter((domain) => classes.some((cls) => cls.domainKey === domain.key));
        const totalAttrs = classes.reduce((sum, cls) => sum + cls.attributes.length, 0);
        preview.value = {
          projectName: projectRes?.data?.name || projectRes?.name || projectRes?.project_name || "",
          version: latest?.version || modelPayload.version || "",
          domains: domainOrder.map((domain) => ({
            ...domain,
            classes: classes.filter((cls) => cls.domainKey === domain.key),
            objectCount: classes.filter((cls) => cls.domainKey === domain.key).length,
            attributeCount: classes.filter((cls) => cls.domainKey === domain.key).reduce((sum, cls) => sum + cls.attributes.length, 0),
          })),
          classes,
          relations,
          stats: {
            domainCount: domainOrder.length,
            objectCount: classes.length,
            attributeCount: totalAttrs,
            version: latest?.version || "",
            dispositionRate: fieldKeys.size ? Math.min(100, Math.round((coveredSourceFields.size / fieldKeys.size) * 1000) / 10) : null,
            attributeCoverage: totalAttrs ? Math.round((targetAttrs.size / totalAttrs) * 1000) / 10 : null,
          },
        };
        if (!openPreviewDomains.value.size && domainOrder.length) {
          openPreviewDomains.value = new Set();
        }
      } catch {
        // leave preview empty if governance ontology read fails
      } finally {
        previewLoading.value = false;
      }
    }

    const previewFilteredDomains = computed(() => {
      const data = preview.value;
      if (!data) return [];
      const keyword = previewSearch.value.trim().toLowerCase();
      const scoped = previewDomainFilter.value
        ? data.domains.filter((domain) => domain.key === previewDomainFilter.value)
        : data.domains;
      return scoped.map((domain) => {
        const classes = keyword
          ? domain.classes.filter((cls) =>
            (cls.className || "").toLowerCase().includes(keyword)
            || (cls.alias || "").toLowerCase().includes(keyword)
            || cls.attributes.some((attr) => (attr.name || "").toLowerCase().includes(keyword) || (attr.alias || "").toLowerCase().includes(keyword)))
          : domain.classes;
        return { ...domain, visibleClasses: classes };
      }).filter((domain) => !keyword || domain.visibleClasses.length);
    });

    const nodePositions = ref(new Map());
    let nodeDrag = null;
    function startNodeDrag(event, node) {
      if (event.button !== 0 || node.locked || nodeDrag) return;
      const matrix = event.currentTarget.parentNode.getScreenCTM();
      if (!matrix) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      nodeDrag = { id: event.pointerId, x: event.clientX, y: event.clientY, node, inverse: matrix.inverse(), moved: false };
    }
    function moveNodeDrag(event) {
      const d = nodeDrag;
      if (!d || d.id !== event.pointerId) return;
      const dx = event.clientX - d.x, dy = event.clientY - d.y;
      if (!d.moved && Math.hypot(dx, dy) <= 4) return;
      d.moved = true;
      const delta = new DOMPoint(dx, dy, 0, 0).matrixTransform(d.inverse);
      nodePositions.value.set(d.node.className, { x: d.node.x + delta.x, y: d.node.y + delta.y });
    }
    function endNodeDrag(event) {
      if (nodeDrag?.id !== event.pointerId) return;
      if (nodeDrag.moved) {
        const el = event.currentTarget;
        const suppress = e => e.stopImmediatePropagation();
        el.addEventListener('click', suppress, { capture: true, once: true });
        setTimeout(() => el.removeEventListener('click', suppress, true), 0);
      }
      nodeDrag = null;
    }
    const previewBaseLayout = computed(() => {
      const data = preview.value;
      if (!data) return { nodes: [], clusters: [], edges: [], canvasW: 480, canvasH: 740 };
      const W = 500;
      const H = 760;
      const centers = {
        sales_process: { x: 168, y: 176 },
        organization: { x: 376, y: 156 },
        customer_master: { x: 320, y: 252 },
        product_catalog: { x: 250, y: 322 },
        transaction: { x: 164, y: 310 },
        service: { x: 100, y: 388 },
        __ungrouped__: { x: 300, y: 512 },
      };
      const nodes = [];
      data.domains.forEach((domain, di) => {
        const center = centers[domain.key] || { x: 240, y: 360 + di * 26 };
        const count = domain.classes.length;
        domain.classes.forEach((cls, index) => {
          const golden = 2.399963229728653;
          const angle = domain.key === "__ungrouped__"
            ? index * golden
            : (index / Math.max(1, count)) * Math.PI * 2 + di;
          const radius = domain.key === "__ungrouped__" ? 24 + 18 * Math.sqrt(index) : 24 + (count > 2 ? 9 * index : 8);
          nodes.push({
            className: cls.className,
            alias: cls.alias || cls.className,
            locked: cls.locked, hint: cls.hint,
            color: domain.color,
            domainKey: domain.key,
            domainName: domain.name,
            x: center.x + Math.cos(angle) * radius,
            y: center.y + Math.sin(angle) * radius,
            vx: 0,
            vy: 0,
          });
        });
      });
      const nodeBy = new Map(nodes.map((n) => [n.className, n]));
      const links = [];
      for (const rel of data.relations) {
        const a = nodeBy.get(rel.from);
        const b = nodeBy.get(rel.to);
        if (a && b && a !== b) links.push([a, b]);
      }
      for (let iter = 0; iter < 260; iter += 1) {
        for (let i = 0; i < nodes.length; i += 1) {
          const a = nodes[i];
          for (let j = i + 1; j < nodes.length; j += 1) {
            const b = nodes[j];
            let dx = b.x - a.x;
            let dy = b.y - a.y;
            let d2 = dx * dx + dy * dy;
            if (d2 < 1) {
              dx = (i - j) * 0.1 + 0.05;
              dy = 0.05;
              d2 = dx * dx + dy * dy;
            }
            if (d2 > 150 * 150) continue;
            const d = Math.sqrt(d2);
            const force = Math.min(36, 1120 / Math.max(d2, 36));
            const fx = (dx / d) * force;
            const fy = (dy / d) * force;
            a.vx -= fx;
            a.vy -= fy;
            b.vx += fx;
            b.vy += fy;
          }
        }
        for (const n of nodes) {
          const c = centers[n.domainKey] || { x: 240, y: 380 };
          const pull = n.domainKey === "__ungrouped__" ? 0.02 : 0.03;
          n.vx += (c.x - n.x) * pull;
          n.vy += (c.y - n.y) * pull;
          n.vx *= 0.86;
          n.vy *= 0.86;
          n.x += n.vx;
          n.y += n.vy;
        }
        for (const [a, b] of links) {
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const d = Math.max(1, Math.sqrt(dx * dx + dy * dy));
          const f = (d - 92) * 0.004;
          const fx = (dx / d) * f;
          const fy = (dy / d) * f;
          a.vx += fx;
          a.vy += fy;
          b.vx -= fx;
          b.vy -= fy;
        }
        for (const n of nodes) {
          if (n.x < 48) { n.x = 48; n.vx *= -0.2; }
          if (n.x > W - 92) { n.x = W - 92; n.vx *= -0.2; }
          if (n.y < 92) { n.y = 92; n.vy *= -0.2; }
          if (n.y > H - 80) { n.y = H - 80; n.vy *= -0.2; }
        }
      }

      // Dragging must not rerun the force simulation on every pointer move.
      return { nodes, data, W, H };
    });
    const previewLayout = computed(() => {
      const base = previewBaseLayout.value;
      if (!base.data) return base;
      const { data, W, H } = base;
      const nodes = base.nodes.map(n => ({ ...n }));
      const nodeBy = new Map(nodes.map(n => [n.className, n]));
      for (const n of nodes) {
        const pos = nodePositions.value.get(n.className);
        if (pos && !n.locked) Object.assign(n, pos);
      }
      const hullOf = (points, pad) => {
        if (!points.length) return [];
        // 先扩张节点再求包络，避免双点、重合和共线域退化成线。
        const sorted = points.flatMap(p => Array.from({ length: 8 }, (_, i) => ({
          x: p.x + pad * Math.cos(i * Math.PI / 4),
          y: p.y + pad * Math.sin(i * Math.PI / 4),
        }))).sort((a, b) => a.x - b.x || a.y - b.y);
        const cross = (o, a, b) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
        const lower = [];
        for (const p of sorted) {
          while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop();
          lower.push(p);
        }
        const upper = [];
        for (let i = sorted.length - 1; i >= 0; i -= 1) {
          const p = sorted[i];
          while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop();
          upper.push(p);
        }
        lower.pop();
        upper.pop();
        return lower.concat(upper);
      };

      const smoothClosed = (pts) => {
        if (!pts.length) return "";
        if (pts.length < 3) {
          return pts.map((p, i) => `${i ? "L" : "M"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ") + " Z";
        }
        const mid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
        const start = mid(pts[pts.length - 1], pts[0]);
        let d = `M ${start.x.toFixed(1)} ${start.y.toFixed(1)}`;
        for (let i = 0; i < pts.length; i += 1) {
          const cur = pts[i];
          const next = pts[(i + 1) % pts.length];
          const m = mid(cur, next);
          d += ` Q ${cur.x.toFixed(1)} ${cur.y.toFixed(1)} ${m.x.toFixed(1)} ${m.y.toFixed(1)}`;
        }
        return d + " Z";
      };

      const widthOf = text => Array.from(String(text)).reduce((w, ch) => w + (ch.charCodeAt(0) > 127 ? 12 : 7), 0);
      const occupied = nodes.flatMap(n => {
        const half = widthOf(n.alias || n.className) / 2 + 3;
        return [{ x: n.x - half, right: n.x + half, y: n.y - 17 }, { x: n.x - 6, right: n.x + 6, y: n.y }];
      });
      const clusters = data.domains.map((domain) => {
        const pts = nodes.filter((n) => n.domainKey === domain.key);
        if (!pts.length) return null;
        const hull = hullOf(pts, domain.key === "__ungrouped__" ? 18 : 22);
        const width = widthOf(`${domain.name} · ${pts.length}`) + 14;
        const labelX = Math.max(4, Math.min(W - width - 4, Math.min(...hull.map(p => p.x)) + 14));
        const base = Math.min(...pts.map(p => p.y)) - 18;
        let labelY = base;
        for (let i = 0; i < H / 8; i++) {
          const y = base + (i % 2 ? -1 : 1) * Math.ceil(i / 2) * 16;
          if (y < 14 || y > H - 6) continue;
          if (!occupied.some(b => b.x < labelX + width && labelX < b.right && Math.abs(y - 4 - b.y) < 15)) {
            labelY = y;
            break;
          }
        }
        occupied.push({ x: labelX, right: labelX + width, y: labelY - 4 });
        return {
          key: domain.key,
          name: domain.name,
          count: pts.length,
          color: domain.color,
          d: smoothClosed(hull),
          labelX,
          labelY,
        };
      }).filter(Boolean);

      const edges = [];
      for (const rel of data.relations) {
        const a = nodeBy.get(rel.from);
        const b = nodeBy.get(rel.to);
        if (!a || !b) continue;
        const mx = (a.x + b.x) / 2;
        const my = (a.y + b.y) / 2;
        const nx = -(b.y - a.y);
        const ny = b.x - a.x;
        const len = Math.max(1, Math.hypot(nx, ny));
        const bend = Math.min(24, len * 0.12) * ((String(rel.key || "").length % 2 === 0) ? 1 : -1);
        const cx2 = mx + (nx / len) * bend;
        const cy2 = my + (ny / len) * bend;
        const loop = rel.from === rel.to || (!nx && !ny);
        const angle = loop ? -Math.PI * 0.75 : Math.atan2(b.y - cy2, b.x - cx2);
        const tx = b.x - 6 * Math.cos(angle);
        const ty = b.y - 6 * Math.sin(angle);
        edges.push({
          arrow: `translate(${tx} ${ty}) rotate(${angle * 180 / Math.PI})`,
          key: rel.key,
          from: rel.from,
          to: rel.to,
          label: rel.label || "关联关系",
          d: loop
            ? `M ${a.x} ${a.y} C ${a.x - 24} ${a.y + 24} ${b.x + 24} ${b.y + 24} ${tx} ${ty}`
            : `M ${a.x} ${a.y} Q ${cx2} ${cy2} ${tx} ${ty}`,
        });
      }
      for (const n of nodes) {
        n.x = Number(n.x.toFixed(1));
        n.y = Number(n.y.toFixed(1));
      }
      return { nodes, clusters, edges, canvasW: W, canvasH: H };
    });

    const previewGraph = computed(() => {
      const layout = previewLayout.value;
      const visible = new Set(
        previewFilteredDomains.value.flatMap((domain) => domain.visibleClasses.map((cls) => cls.className)),
      );
      const nodes = layout.nodes.filter((node) => visible.has(node.className));
      let fitTransform = "";
      if (previewDomainFilter.value && nodes.length) {
        let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
        for (const node of nodes) {
          const margin = Math.max(40, Array.from(node.alias || node.className).length * 6 + 16);
          left = Math.min(left, node.x - margin);
          right = Math.max(right, node.x + margin);
          top = Math.min(top, node.y - 48);
          bottom = Math.max(bottom, node.y + 48);
        }
        const fit = Math.min(2.5, layout.canvasW / (right - left), layout.canvasH / (bottom - top));
        fitTransform = `translate(${layout.canvasW / 2} ${layout.canvasH / 2}) scale(${fit}) translate(${-(left + right) / 2} ${-(top + bottom) / 2})`;
      }
      return {
        ...layout,
        fitTransform,
        nodes,
        clusters: layout.clusters.filter((cluster) => previewFilteredDomains.value.some((domain) => domain.key === cluster.key)),
        edges: layout.edges.filter((edge) => visible.has(edge.from) && visible.has(edge.to)),
      };
    });

    const previewGraphTransform = computed(() => {
      const zoom = previewZoom.value;
      const cx = previewLayout.value.canvasW / 2;
      const cy = previewLayout.value.canvasH / 2;
      return `translate(${(cx * (1 - zoom) + previewPanX.value).toFixed(1)} ${(cy * (1 - zoom) + previewPanY.value).toFixed(1)}) scale(${zoom.toFixed(3)}) ${previewGraph.value.fitTransform}`;
    });

    const allPreviewDomainsOpen = computed(() => {
      const total = previewFilteredDomains.value.length;
      if (!total) return false;
      return previewFilteredDomains.value.every((domain) => openPreviewDomains.value.has(domain.key));
    });

    const previewSelectedClassInfo = computed(() => {
      const data = preview.value;
      if (!data || !previewSelectedClass.value) return null;
      const cls = data.classes.find((item) => item.className === previewSelectedClass.value);
      if (!cls) return null;
      return {
        ...cls,
        relations: data.relations.filter((relation) => relation.from === cls.className || relation.to === cls.className),
      };
    });

    const previewStats = computed(() => preview.value?.stats || { domainCount: 0, objectCount: 0, attributeCount: 0, version: "", dispositionRate: null, attributeCoverage: null });

    function togglePreviewDomain(key) {
      const next = new Set(openPreviewDomains.value);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      openPreviewDomains.value = next;
    }

    function setPreviewDomainFilter(key) {
      const next = previewDomainFilter.value === key ? "" : key;
      previewDomainFilter.value = next;
      resetPreviewView();
      if (next) {
        const set = new Set(openPreviewDomains.value);
        set.add(next);
        openPreviewDomains.value = set;
      }
      const visible = new Set(previewFilteredDomains.value.flatMap((domain) => domain.visibleClasses.map((cls) => cls.className)));
      if (previewSelectedClass.value && !visible.has(previewSelectedClass.value)) {
        previewSelectedClass.value = "";
      }
    }

    function toggleAllPreviewDomains() {
      if (allPreviewDomainsOpen.value) {
        openPreviewDomains.value = new Set();
      } else {
        openPreviewDomains.value = new Set(previewFilteredDomains.value.map((domain) => domain.key));
      }
    }

    function selectPreviewClass(className) {
      previewSelectedClass.value = previewSelectedClass.value === className ? "" : className;
      previewDetailTab.value = "attributes";
      if (inspectorOpen.value && previewSelectedClass.value) {
        instance.state.set("selectedClass", { className: "platform:ObjectType", primaryKey: previewSelectedClass.value });
      }
    }

    function closePreviewDetail() {
      previewSelectedClass.value = "";
    }

    function openFullInspector(className) {
      const name = className || previewSelectedClass.value || selectedClass.value?.primaryKey || "";
      if (!name) {
        showNotice("dgov.preview");
        return;
      }
      previewSelectedClass.value = name;
      instance.state.set("selectedClass", { className: "platform:ObjectType", primaryKey: name });
      inspectorOpen.value = true;
    }

    function resetPreviewView() {
      previewZoom.value = 1;
      previewPanX.value = 0;
      previewPanY.value = 0;
      previewPanning.value = false;
    }

    function zoomPreviewBy(factor, anchor) {
      const old = previewZoom.value;
      const next = Number(Math.max(0.08, Math.min(3, old * factor)).toFixed(3));
      const { canvasW, canvasH } = previewLayout.value;
      const k = 1 - next / old;
      previewPanX.value += ((anchor?.x ?? canvasW / 2) - canvasW / 2 - previewPanX.value) * k;
      previewPanY.value += ((anchor?.y ?? canvasH / 2) - canvasH / 2 - previewPanY.value) * k;
      previewZoom.value = next;
    }

    function onPreviewWheel(event) {
      const matrix = event.currentTarget.getScreenCTM();
      if (!matrix || !matrix.a || !matrix.d) return;
      const anchor = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
      zoomPreviewBy(Math.exp(-event.deltaY * 0.0015), anchor);
    }

    let previewPanState = null;
    function startPreviewPan(event) {
      if (event.button !== 0 || event.target !== event.currentTarget) return;
      previewPanState = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        originX: previewPanX.value,
        originY: previewPanY.value,
        scale: 1 / (event.currentTarget.getScreenCTM()?.a || 1),
      };
      previewPanning.value = true;
      try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* optional */ }
    }

    function movePreviewPan(event) {
      if (!previewPanState || previewPanState.pointerId !== event.pointerId) return;
      previewPanX.value = previewPanState.originX + (event.clientX - previewPanState.startX) * previewPanState.scale;
      previewPanY.value = previewPanState.originY + (event.clientY - previewPanState.startY) * previewPanState.scale;
    }

    function endPreviewPan(event) {
      if (!previewPanState) return;
      if (event && previewPanState.pointerId !== event.pointerId) return;
      previewPanState = null;
      previewPanning.value = false;
    }

    function showNotice(key) {
      const text = t(key);
      noticeText.value = text === key ? key : text;
      clearTimeout(noticeTimer);
      noticeTimer = setTimeout(() => { noticeText.value = ""; }, 2600);
    }

    function openModelingCanvas() {
      modelingOpen.value = true;
    }
    function openQuality() {
      qualityOpen.value = true;
    }
    function closeQuality() {
      qualityOpen.value = false;
    }
    function toggleFullscreen() {
      const target = document.querySelector(".dgov-project");
      if (!target) return;
      if (document.fullscreenElement) {
        void document.exitFullscreen?.();
      } else if (target.requestFullscreen) {
        target.requestFullscreen().catch(() => showNotice("dgov.fullscreen"));
      } else {
        showNotice("dgov.fullscreen");
      }
    }
    function openPreview() {
      openFullInspector();
    }

    function resetPreviewLayout() {
      nodeDrag = null;
      nodePositions.value.clear();
      resetPreviewView();
      refresh();
    }
    function closeModelingCanvas() {
      modelingOpen.value = false;
    }
    function onCloseModelingCanvas() {
      closeModelingCanvas();
    }

    function prefillPrompt(kind) {
      if (kind === "manual") {
        openModelingCanvas();
        return;
      }
      const text = PROMPTS[kind];
      if (!text) return;
      draft.value = text;
      noticeText.value = "";
      clearTimeout(noticeTimer);
    }

    function prefillToolPrompt(kind) {
      const text = PROMPTS[kind];
      if (!text) return;
      draft.value = text;
      noticeText.value = "";
      clearTimeout(noticeTimer);
    }

    function openConversation() {
      conversationOpen.value = true;
    }
    function startNewConversation() {
      conversationSessionId.value = "";
      conversationDraft.value = "";
      if (preferredAgentId.value) conversationAgentId.value = preferredAgentId.value;
      conversationOpen.value = true;
    }
    function openConversationSession(session) {
      if (!session?.id) return;
      conversationSessionId.value = session.id;
      conversationDraft.value = "";
      conversationAgentId.value = session.agentId || preferredAgentId.value || "";
      conversationOpen.value = true;
    }
    function onExplainFinding(event) {
      const text = String(event?.detail?.text || "").trim();
      if (!text) return;
      conversationSessionId.value = "";
      conversationAgentId.value = preferredAgentId.value || conversationAgentId.value || "";
      conversationDraft.value = text;
      conversationOpen.value = true;
    }
    function closeConversation() {
      conversationOpen.value = false;
    }
    function onOpenConversationDraft(event) {
      onExplainFinding(event);
    }
    const filteredConversations = computed(() => {
      const keyword = conversationSearch.value.trim().toLowerCase();
      if (!keyword) return conversationSessions.value;
      return conversationSessions.value.filter((session) => String(session.title || "").toLowerCase().includes(keyword));
    });
    function formatConversationDate(value) {
      if (!value) return "";
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return "";
      const now = new Date();
      const diff = now.getTime() - date.getTime();
      if (diff >= 0 && diff < 3600000) return `${Math.max(1, Math.floor(diff / 60000))} 分钟前`;
      if (diff >= 3600000 && diff < 86400000) return `${Math.floor(diff / 3600000)} 小时前`;
      if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}月${date.getDate()}日`;
      return `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
    }
    function toggleConversationSearch() {
      conversationSearchOpen.value = !conversationSearchOpen.value;
      if (!conversationSearchOpen.value) conversationSearch.value = "";
    }
    async function fetchConversationList() {
      try {
        const tk = localStorage.getItem("data_agent_token");
        if (!tk) return;
        const agentRes = await fetch("/api/assistant/agents", { headers: { tk, Accept: "application/json" } });
        if (!agentRes.ok) return;
        const agentBody = await agentRes.json();
        const agents = Array.isArray(agentBody?.agents) ? agentBody.agents : Array.isArray(agentBody?.data?.agents) ? agentBody.data.agents : [];
        const governanceAgent = agents.find((agent) => /datagov|governance|治理/i.test(`${agent.name || ""} ${agent.description || ""}`));
        const targetAgent = governanceAgent || agents.find((agent) => agent.enabled !== false) || null;
        if (!targetAgent?.id) return;
        preferredAgentId.value = targetAgent.id;
        if (!conversationAgentId.value) conversationAgentId.value = targetAgent.id;
        const sessionRes = await fetch(`/api/assistant/sessions?agentId=${encodeURIComponent(targetAgent.id)}&limit=50`, { headers: { tk, Accept: "application/json" } });
        if (!sessionRes.ok) return;
        const sessionBody = await sessionRes.json();
        const sessions = Array.isArray(sessionBody?.sessions) ? sessionBody.sessions : Array.isArray(sessionBody?.data?.sessions) ? sessionBody.data.sessions : [];
        conversationSessions.value = sessions.filter((session) => session && session.id);
      } catch {
        // conversation history is complementary; keep the workbench usable if it fails
      }
    }
    function sendDraft() {
      const text = draft.value.trim();
      if (!text) return;
      conversationSessionId.value = "";
      conversationAgentId.value = preferredAgentId.value || conversationAgentId.value || "";
      conversationDraft.value = text;
      draft.value = "";
      conversationOpen.value = true;
    }

    function onComposerKeydown(event) {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      sendDraft();
    }

    async function fetchMenuCounts() {
      try {
        const headers = { "Content-Type": "application/json" };
        try {
          const tk = localStorage.getItem("data_agent_token");
          if (tk) headers.tk = tk;
        } catch {
          // no storage access
        }
        const sessionRes = await fetch("/api/datagov-session", { method: "POST", headers, body: "{}", credentials: "same-origin" });
        if (!sessionRes.ok) return;
        const sessionBody = await sessionRes.json();
        const token = sessionBody?.accessToken;
        const pid = Number(sessionBody?.projectId || 0);
        if (!token || !pid) return;
        const base = "/apps/app-datagov-workbench/api";
        const auth = { Authorization: `Bearer ${token}`, Accept: "application/json" };
        const [sourcesRes, semanticsRes] = await Promise.all([
          fetch(`${base}/v1/data-access/sources?project_id=${pid}`, { headers: auth }).catch(() => null),
          fetch(`${base}/v1/analytics-semantics?project_id=${pid}`, { headers: auth }).catch(() => null),
        ]);
        const sourcesJson = sourcesRes?.ok ? await sourcesRes.json().catch(() => null) : null;
        const semanticsJson = semanticsRes?.ok ? await semanticsRes.json().catch(() => null) : null;
        const sourceList = sourcesJson?.data?.sources || sourcesJson?.sources || [];
        const semanticList = semanticsJson?.data?.items || semanticsJson?.items || [];
        menuCounts.value = {
          source: Array.isArray(sourceList) ? sourceList.length : 0,
          semantics: Array.isArray(semanticList) ? semanticList.length : 0,
        };
      } catch {
        // menu counts are complementary; never block the workbench
      }
    }

    function refresh() {
      if (busy.value || typeof refreshObjects !== "function") return;
      void refreshObjects();
    }

    onMounted(() => {
      window.addEventListener("dgov:close-modeling-canvas", onCloseModelingCanvas);
      window.addEventListener("dgov:explain-finding", onExplainFinding);
      window.addEventListener("dgov:open-conversation-draft", onOpenConversationDraft);
      void fetchMenuCounts();
      void fetchConversationList();
      void fetchOntologyPreview();
    });

    onBeforeUnmount(() => {
      clearTimeout(noticeTimer);
      window.removeEventListener("dgov:close-modeling-canvas", onCloseModelingCanvas);
      window.removeEventListener("dgov:explain-finding", onExplainFinding);
      window.removeEventListener("dgov:open-conversation-draft", onOpenConversationDraft);
    });

    return {
      t,
      draft,
      resourceVisible,
      conversationOpen,
      openConversation,
      startNewConversation,
      openConversationSession,
      closeConversation,
      conversationSessionId,
      conversationDraft,
      conversationSessions,
      filteredConversations,
      conversationSearch,
      conversationSearchOpen,
      formatConversationDate,
      toggleConversationSearch,
      modelingOpen,
      openModelingCanvas,
      closeModelingCanvas,
      qualityOpen,
      openQuality,
      closeQuality,
      toggleFullscreen,
      openPreview,
      noticeText,
      navItems,
      menuCounts,
      activeModule,
      selectModule,
      refreshing: busy,
      objectTotal,
      selectedObjectLabel,
      preview,
      previewLoading,
      previewSearch,
      previewDomainFilter,
      previewZoom,
      previewPanX,
      previewPanY,
      previewPanning, startNodeDrag, moveNodeDrag, endNodeDrag,
      openPreviewDomains,
      previewFilteredDomains,
      previewLayout,
      previewGraph,
      previewGraphTransform,
      allPreviewDomainsOpen,
      setPreviewDomainFilter,
      toggleAllPreviewDomains,
      openFullInspector,
      resetPreviewView,
      zoomPreviewBy,
      onPreviewWheel,
      startPreviewPan,
      movePreviewPan,
      endPreviewPan,
      resetPreviewLayout,
      selectedClass,
      previewSelectedClass,
      previewSelectedClassInfo,
      previewDetailTab,
      previewStats,
      togglePreviewDomain,
      selectPreviewClass,
      closePreviewDetail,
      inspectorOpen,
      openInspector,
      closeInspector,
      showNotice,
      prefillPrompt,
      prefillToolPrompt,
      sendDraft,
      onComposerKeydown,
      refresh,
    };
  },
});
