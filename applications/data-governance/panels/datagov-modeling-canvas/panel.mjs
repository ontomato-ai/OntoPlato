import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

const DG_API = "/apps/app-datagov-workbench/api";
const CANVAS_W = 1080;

const DOMAIN_COLORS = {
  organization: "#5b6ee1",
  customer_master: "#0ea5a4",
  sales_process: "#f59e0b",
  product_catalog: "#a855f7",
  transaction: "#3b82f6",
  service: "#ef4444",
  __ungrouped__: "#94a3b8",
};
const DOMAIN_FALLBACK_COLORS = ["#6366f1", "#14b8a6", "#f97316", "#8b5cf6", "#0ea5e9", "#e11d48", "#64748b"];
const KIND_LABELS = {
  direct: "直接映射",
  date_format: "日期格式",
  type_cast: "类型转换",
  identity: "身份映射",
  null_normalize: "空值归一",
  enum_map: "枚举映射",
  regex_extract: "正则提取",
  aggregate: "聚合派生",
  derived: "派生字段",
  ignored: "不参与",
};
const KIND_COLORS = {
  direct: "#3b82f6",
  date_format: "#f59e0b",
  type_cast: "#8b5cf6",
  identity: "#10b981",
  null_normalize: "#06b6d4",
  enum_map: "#ec4899",
  regex_extract: "#f97316",
};
const MAPPING_EDIT_KINDS = [
  { key: "direct", label: "直接映射" },
  { key: "date_format", label: "日期格式" },
  { key: "type_cast", label: "类型转换" },
  { key: "null_normalize", label: "空值归一" },
  { key: "enum_map", label: "枚举映射" },
  { key: "regex_extract", label: "正则提取" },
];

const ss = { token: "", projectId: 0, expiresAt: 0, pending: null };

function platformHeaders() {
  const headers = { "Content-Type": "application/json" };
  try {
    const token = localStorage.getItem("data_agent_token");
    if (token) headers.tk = token;
    const apiKey = localStorage.getItem("data_agent_apikey");
    if (apiKey) headers["x-api-key"] = apiKey;
  } catch {
    // storage may be unavailable in a host frame
  }
  return headers;
}

async function ensureSession(force = false) {
  const fresh = ss.token && ss.expiresAt && Date.now() < ss.expiresAt - 5000;
  if (!force && fresh) return ss;
  if (!force && ss.pending) return ss.pending;
  ss.pending = (async () => {
    const response = await fetch("/api/datagov-session", {
      method: "POST",
      headers: platformHeaders(),
      body: "{}",
      credentials: "same-origin",
    });
    if (!response.ok) throw new Error(`会话桥接失败（HTTP ${response.status}）`);
    const body = await response.json();
    if (!body?.accessToken) throw new Error("平台未返回数据治理访问凭据");
    ss.token = body.accessToken;
    ss.projectId = Number(body.projectId || 0);
    ss.expiresAt = Number(body.expiresAt || 0) * 1000 || Date.now() + 240000;
    if (!ss.projectId) {
      const res = await fetch(`${DG_API}/v1/projects`, { headers: { Authorization: `Bearer ${ss.token}`, Accept: "application/json" } });
      const json = await res.json().catch(() => null);
      const list = Array.isArray(json) ? json : (json?.data?.projects || json?.data || json?.projects || []);
      ss.projectId = Number((Array.isArray(list) ? list[0] : null)?.id || 0);
      if (!ss.projectId) throw new Error("当前账号没有可访问的数据治理项目");
    }
    return ss;
  })();
  try {
    return await ss.pending;
  } finally {
    ss.pending = null;
  }
}

async function dgRequest(path, options = {}, retry = true) {
  await ensureSession();
  const headers = {
    Authorization: `Bearer ${ss.token}`,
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
  if (payload && typeof payload === "object" && Object.prototype.hasOwnProperty.call(payload, "data")) {
    return payload.data;
  }
  return payload;
}

function normalizeKind(def) {
  const semantic = def?.semantic_mapping || {};
  const raw = String(semantic.mapping_type || def?.rule_mapping_type || "").toLowerCase();
  if (raw === "identity") return "identity";
  if (raw === "date_format" || raw === "date") return "date_format";
  if (raw === "type_cast" || raw === "cast") return "type_cast";
  if (raw === "ignored") return "ignored";
  if (raw === "field_unresolved" || raw === "unresolved") return "unresolved";
  return raw || "direct";
}

function kindLabel(kind) {
  return KIND_LABELS[kind] || "转换映射";
}

function kindColor(kind) {
  return KIND_COLORS[kind] || "#64748b";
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
    const datasetReady = ref(false);
    const loadError = ref("");
    const projectName = ref("");
    const rawTables = ref([]);
    const rawClasses = ref([]);
    const rawDomains = ref([]);
    const rawRelations = ref([]);
    const definitions = ref([]);
    const sourceNames = ref({});
    const sourceTypes = ref({});

    const queueSearch = ref("");
    const treeSearch = ref("");
    const openQueueGroups = ref(new Set());
    const openTables = ref(new Set());
    const openDomains = ref(new Set());
    const openObjects = ref(new Set());
    const focusedFieldKey = ref("");
    const focusedAttrKey = ref("");
    const selectedClassName = ref("");
    const viewTab = ref("projection");
    const activeKind = ref("all");
    const lineageTipVisible = ref(true);
    const ontologyId = ref(0);
    const saving = ref(false);
    const dragState = ref(null);
    const dropTargetKey = ref("");
    const selectedWireKey = ref("");
    const mappingForm = reactive({
      kind: "direct",
      inputFormat: "",
      outputFormat: "",
      emptyValues: "",
      enumJson: "{}",
      defaultValue: "",
      pattern: "",
      group: "0",
      error: "",
      saving: false,
    });
    const pendingDelete = ref("");
    const mappingPickKey = ref("");
    const dialog = ref(null);
    const editing = ref({ kind: "", key: "" });
    const form = ref({});
    const formError = ref("");
    const dialogSaving = ref(false);
    const confirmBox = ref(null);
    const confirmBusy = ref(false);
    const remapDraft = ref(null);
    const datasetOpen = ref(false);
    const datasetBusy = ref("");
    const datasetResult = ref(null);
    const datasetError = ref("");
    const datasetForm = ref({
      tableKey: "",
      name: "",
      kind: "project",
      sourceKeys: [],
      columns: [],
      keys: [],
      arrayField: "",
      memberField: "",
      memberKey: "member_id",
      countField: "",
      skipEmpty: false,
      members: [],
    });
    const onlyUnresolved = ref(false);
    const cardMenu = ref("");
    const mappingFocus = ref("table");
    const focusObjectName = ref("");
    const objectFocusSearch = ref("");
    const doneTables = ref(new Set());
    let doneStorageLoadedFor = 0;
    const doneCount = computed(() => tables.value.filter((table) => doneTables.value.has(table.key)).length);
    const projDrag = ref(null);
    const projDrop = ref({ kind: "", key: "" });
    const orbitDrag = ref(null);
    const ATTR_TYPES = ["string", "varchar", "text", "int", "bigint", "float", "decimal", "boolean", "date", "datetime", "timestamp", "json"];

    const stageEl = ref(null);
    const scale = ref(1);
    const pan = ref({ x: 0, y: 0 });
    const dragging = ref(false);
    let dragStart = null;

    const unresolvedFieldKeys = computed(() => {
      const keys = new Set();
      for (const def of definitions.value) {
        if (!def) continue;
        const kind = normalizeKind(def);
        const status = String(def.status || "").toLowerCase();
        if (kind !== "unresolved" && status !== "unresolved") continue;
        const sources = Array.isArray(def.source_fields) && def.source_fields.length ? def.source_fields : [def.source];
        for (const source of sources || []) {
          if (!source) continue;
          keys.add(`${source.datasource_id}::${source.table_name}::${source.field_name}`);
        }
      }
      return keys;
    });

    const unresolvedCount = computed(() => unresolvedFieldKeys.value.size);

    const tables = computed(() => {
      const fieldDefs = new Map();
      for (const def of definitions.value) {
        if (!def || def.status === "ignored") continue;
        const sources = Array.isArray(def.source_fields) && def.source_fields.length ? def.source_fields : [def.source];
        const target = def.target || {};
        const className = String(target.class_name || target.entity_key || "").trim();
        const attrName = String(target.attribute_name || "").trim();
        if (!className || !attrName) continue;
        const kind = normalizeKind(def);
        if (kind === "unresolved" || kind === "ignored") continue;
        const mapping = {
          defId: def.id || "",
          className,
          classAlias: target.class_alias || className,
          attrName,
          attrAlias: target.attribute_alias || attrName,
          kind,
          kindLabel: kindLabel(kind),
        };
        for (const source of sources || []) {
          if (!source) continue;
          const key = `${source.datasource_id}::${source.table_name}::${source.field_name}`;
          const list = fieldDefs.get(key) || [];
          if (!list.some((item) => item.className === mapping.className && item.attrName === mapping.attrName)) {
            list.push(mapping);
          }
          fieldDefs.set(key, list);
        }
      }

      return rawTables.value.map((table) => {
        const fields = table.fields.map((field) => {
          const mappings = fieldDefs.get(field.key) || [];
          const unique = mappings.filter((item, index, arr) =>
            arr.findIndex((other) => other.className === item.className && other.attrName === item.attrName) === index,
          );
          const primary = unique.find((item) => item.kind !== "identity") || unique[0] || null;
          const state = unique.length ? "mapped" : "unmapped";
          return {
            ...field,
            state,
            pending: unresolvedFieldKeys.value.has(field.key),
            kindLabel: primary ? primary.kindLabel : t("dgov.canvas.attrUnmapped"),
            kind: primary?.kind || "",
            className: primary?.className || "",
            classAlias: primary?.classAlias || "",
            attrName: primary?.attrName || "",
            attrAlias: primary?.attrAlias || "",
            mappings: unique.map((item) => ({
              defId: item.defId || "",
              className: item.className,
              attrName: item.attrName,
              kind: item.kind,
              kindLabel: item.kindLabel,
            })),
          };
        });
        const mappedFields = fields.filter((field) => field.state !== "unmapped").length;
        const mappingKinds = new Set(fields.filter((field) => field.kind).map((field) => field.kind));
        return {
          ...table,
          fields,
          mappedFields,
          state: fields.some((field) => field.state === "conflict") ? "conflict" : mappedFields > 0 ? "mapped" : "unmapped",
          mappingKinds,
        };
      });
    });

    const fieldIndex = computed(() => {
      const index = new Map();
      for (const table of tables.value) {
        for (const field of table.fields) index.set(field.key, { table, field });
      }
      return index;
    });

    const attrIndex = computed(() => {
      const index = new Map();
      for (const table of tables.value) {
        for (const field of table.fields) {
          for (const mapping of field.mappings || []) {
            if (!mapping.className || !mapping.attrName) continue;
            const key = `${mapping.className}::${mapping.attrName}`;
            if (!index.has(key)) {
              index.set(key, {
                defId: mapping.defId || "",
                table,
                field,
                kind: mapping.kind,
                kindLabel: mapping.kindLabel,
              });
            }
          }
        }
      }
      return index;
    });

    const domainMap = computed(() => {
      const map = new Map();
      let index = 0;
      for (const domain of rawDomains.value || []) {
        const key = String(domain.domain_key || domain.key || domain.id || "").trim();
        if (!key) continue;
        const name = domain.name_zh || domain.name || key;
        map.set(key, { key, name, color: DOMAIN_COLORS[key] || DOMAIN_FALLBACK_COLORS[index % DOMAIN_FALLBACK_COLORS.length] });
        index += 1;
      }
      if (!map.has("__ungrouped__")) {
        map.set("__ungrouped__", { key: "__ungrouped__", name: "未分域对象", color: DOMAIN_COLORS.__ungrouped__ });
      }
      return map;
    });

    const classes = computed(() => rawClasses.value.map((cls) => {
      const className = cls.class_name || cls.entity_key || cls.id || "";
      const domainKey = cls.domain_key || cls.domain || "__ungrouped__";
      const domain = domainMap.value.get(domainKey) || domainMap.value.get("__ungrouped__");
      const attributes = (cls.attributes || []).map((attr) => {
        const name = attr.name || attr.attr_key || "";
        const system = Boolean(attr.generation_spec?.system_generated)
          || (attr.is_primary_key && name === "id" && Boolean(attr.source_field_refs?.identity_rule || attr.generation_spec));
        const mapping = attrIndex.value.get(`${className}::${name}`);
        const state = system ? "system" : mapping ? "mapped" : "unmapped";
        return {
          key: `${className}::${name}`,
          name,
          alias: attr.alias || attr.name_zh || name,
          type: attr.type || attr.data_type || "",
          state,
          system,
          mapping: mapping || null,
          mappingLabel: system ? t("dgov.canvas.systemAttr") : mapping ? `${mapping.kindLabel} · ${mapping.table.tableName}.${mapping.field.name}` : t("dgov.canvas.attrUnmapped"),
        };
      });
      const mappedCount = attributes.filter((attr) => attr.state !== "unmapped").length;
      return {
        className,
        alias: cls.class_alias || cls.name_zh || cls.class_name || className,
        description: cls.description || "",
        domainKey,
        domainName: domain?.name || "未分域对象",
        color: domain?.color || DOMAIN_COLORS.__ungrouped__,
        attributes,
        mappedCount,
      };
    }));

    const classByName = computed(() => new Map(classes.value.map((cls) => [cls.className, cls])));

    const totalFields = computed(() => tables.value.reduce((sum, table) => sum + table.fields.length, 0));
    const totalAttributes = computed(() => classes.value.reduce((sum, cls) => sum + cls.attributes.length, 0));

    const stats = computed(() => {
      let mapped = 0;
      let unmapped = 0;
      for (const table of tables.value) {
        for (const field of table.fields) {
          if (field.state === "mapped") mapped += 1;
          else unmapped += 1;
        }
      }
      const conflict = definitions.value.filter((def) => {
        const status = String(def?.status || "").toLowerCase();
        const semanticStatus = String(def?.semantic_mapping?.status || "").toLowerCase();
        return status === "conflict" || semanticStatus === "conflict";
      }).length;
      return { mapped, unmapped, conflict };
    });

    const mappedTableCount = computed(() => tables.value.filter((table) => table.mappedFields > 0).length);

    const queueGroups = computed(() => {
      const keyword = queueSearch.value.trim().toLowerCase();
      const bySource = new Map();
      for (const table of tables.value) {
        if (keyword) {
          const hit = (table.tableName || "").toLowerCase().includes(keyword)
            || (table.alias || "").toLowerCase().includes(keyword)
            || table.fields.some((field) => (field.name || "").toLowerCase().includes(keyword) || (field.alias || "").toLowerCase().includes(keyword));
          if (!hit) continue;
        }
        if (!bySource.has(table.sourceId)) {
          bySource.set(table.sourceId, {
            key: String(table.sourceId),
            name: table.sourceName,
            type: table.sourceType,
            tables: [],
            fieldCount: 0,
          });
        }
        const group = bySource.get(table.sourceId);
        group.tables.push(table);
        group.fieldCount += table.fields.length;
      }
      return Array.from(bySource.values());
    });

    const tableNodes = computed(() => {
      const columns = 7;
      return tables.value.map((table, index) => {
        const alias = table.alias || table.tableName;
        const showScript = Boolean(table.alias && table.alias !== table.tableName);
        return {
          ...table,
          x: 34 + (index % columns) * 146,
          y: 66 + Math.floor(index / columns) * 40,
          w: 132,
          h: 32,
          label: alias,
          script: showScript ? table.tableName : "",
          color: table.state === "unmapped" ? "#fff8ec" : "#ffffff",
        };
      });
    });

    const tablePos = computed(() => new Map(tableNodes.value.map((item) => [item.key, item])));

    const layout = computed(() => {
      const domainOrder = [];
      for (const domain of rawDomains.value || []) {
        const key = String(domain.domain_key || domain.key || domain.id || "").trim();
        if (key && domainMap.value.has(key) && !domainOrder.includes(key)) domainOrder.push(key);
      }
      if (classes.value.some((cls) => cls.domainKey === "__ungrouped__")) domainOrder.push("__ungrouped__");
      const groups = new Map();
      for (const cls of classes.value) {
        if (!groups.has(cls.domainKey)) groups.set(cls.domainKey, []);
        groups.get(cls.domainKey).push(cls);
      }
      const orderedKeys = domainOrder.filter((key) => groups.has(key));
      for (const key of groups.keys()) if (!orderedKeys.includes(key)) orderedKeys.push(key);

      const cardW = 116;
      const cardH = 28;
      const gapX = 8;
      const gapY = 6;
      const padX = 10;
      const padTop = 28;
      const padBottom = 10;
      const clusters = [];
      const objectNodes = [];
      const objectPos = new Map();
      const maxRowWidth = CANVAS_W - 48;
      let cursorX = 26;
      let cursorY = 354;
      let rowHeight = 0;

      for (const key of orderedKeys) {
        const list = groups.get(key) || [];
        const domain = domainMap.value.get(key) || domainMap.value.get("__ungrouped__");
        const cols = list.length > 10 ? 4 : list.length > 1 ? 2 : 1;
        const rows = Math.max(1, Math.ceil(list.length / cols));
        const w = padX * 2 + cols * cardW + (cols - 1) * gapX;
        const h = padTop + rows * cardH + (rows - 1) * gapY + padBottom;
        if (cursorX + w > maxRowWidth && cursorX > 26) {
          cursorX = 26;
          cursorY += rowHeight + 12;
          rowHeight = 0;
        }
        const cluster = { key, name: domain.name, color: domain.color, classes: list, x: cursorX, y: cursorY, w, h };
        clusters.push(cluster);
        list.forEach((cls, index) => {
          const col = index % cols;
          const row = Math.floor(index / cols);
          const x = cursorX + padX + col * (cardW + gapX);
          const y = cursorY + padTop + row * (cardH + gapY);
          const node = {
            className: cls.className,
            label: cls.alias || cls.className,
            x,
            y,
            w: cardW,
            h: cardH,
            color: domain.color,
            mappedCount: cls.mappedCount,
          };
          objectNodes.push(node);
          objectPos.set(cls.className, node);
        });
        cursorX += w + 12;
        rowHeight = Math.max(rowHeight, h);
      }
      const bottom = cursorY + rowHeight;
      return { clusters, objectNodes, objectPos, canvasH: Math.max(720, bottom + 44) };
    });

    const domainClusters = computed(() => layout.value.clusters);
    const objectNodes = computed(() => layout.value.objectNodes);
    const objectPos = computed(() => layout.value.objectPos);
    const CANVAS_H = computed(() => layout.value.canvasH);

    const rawEdges = computed(() => {
      const grouped = new Map();
      for (const table of tables.value) {
        for (const field of table.fields) {
          if (!field.className) continue;
          const key = `${table.key}=>${field.className}`;
          let edge = grouped.get(key);
          if (!edge) {
            edge = { key, tableKey: table.key, className: field.className, count: 0, kinds: new Set(), fields: [] };
            grouped.set(key, edge);
          }
          edge.count += 1;
          edge.kinds.add(field.kind || "direct");
          edge.fields.push(field);
        }
      }
      return Array.from(grouped.values());
    });

    const activeEdgeKeys = computed(() => {
      const keys = new Set();
      const tableKey = selectedTableKey.value;
      const className = selectedClassName.value;
      const fieldEntry = focusedFieldKey.value ? fieldIndex.value.get(focusedFieldKey.value) : null;
      const attrEntry = focusedAttrKey.value ? attrIndex.value.get(focusedAttrKey.value) : null;
      for (const edge of rawEdges.value) {
        if (tableKey && edge.tableKey === tableKey) keys.add(edge.key);
        if (className && edge.className === className) keys.add(edge.key);
        if (fieldEntry && edge.tableKey === fieldEntry.table.key && edge.className === fieldEntry.field.className) keys.add(edge.key);
        if (attrEntry && edge.tableKey === attrEntry.table.key && edge.className === attrEntry.field.className) keys.add(edge.key);
      }
      return keys;
    });

    const visibleEdges = computed(() => {
      const pos = objectPos.value;
      const tpos = tablePos.value;
      const activeKeys = activeEdgeKeys.value;
      const result = [];
      for (const edge of rawEdges.value) {
        if (activeKind.value !== "all") {
          if (activeKind.value === "unmapped") continue;
          if (!edge.kinds.has(activeKind.value)) continue;
        }
        const table = tpos.get(edge.tableKey);
        const object = pos.get(edge.className);
        if (!table || !object) continue;
        const x1 = table.x + table.w / 2;
        const y1 = table.y + table.h;
        const x2 = object.x + object.w / 2;
        const y2 = object.y;
        const bend = Math.max(28, Math.abs(y2 - y1) * 0.42);
        const path = `M ${x1} ${y1} C ${x1} ${y1 + bend}, ${x2} ${y2 - bend}, ${x2} ${y2}`;
        const cls = classByName.value.get(edge.className);
        result.push({
          ...edge,
          path,
          color: cls?.color || "#64748b",
          active: activeKeys.has(edge.key),
        });
      }
      return result;
    });

    const PROJ_W = 900;
    const PROJ_H = 1060;
    const PROJ_CAM = { yaw: -0.32, pitch: 32 * Math.PI / 180, scale: 0.64, cx: 450, cy: 558, D: 2400 };
    const flattened = ref(false);
    const hoverEndpoint = ref('');
    const camYaw = ref(PROJ_CAM.yaw);
    const camPitch = ref(PROJ_CAM.pitch);

    // 两层分别投影，层间距按实际透视边界计算。
    function projPoint(x, y, offsetY = 0) {
      const yaw = flattened.value ? 0 : camYaw.value;
      const pitch = flattened.value ? Math.PI / 2 : camPitch.value;
      const c = Math.cos(yaw), s = Math.sin(yaw);
      const z = y * c - x * s;
      const depth = -z * Math.cos(pitch);
      const f = Math.max(0.28, PROJ_CAM.D / Math.max(220, PROJ_CAM.D + depth));
      return {
        x: PROJ_CAM.cx + (x * c + y * s) * PROJ_CAM.scale * f,
        y: PROJ_CAM.cy + z * Math.sin(pitch) * PROJ_CAM.scale * f + offsetY,
      };
    }

    function plate(x0, x1, y0, y1, offsetY = 0) {
      const corners = [[x0,y0], [x1,y0], [x1,y1], [x0,y1]].map(([x,y]) => projPoint(x,y,offsetY));
      const xs = corners.map(p => p.x), ys = corners.map(p => p.y);
      return {
        points: corners.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' '),
        left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys),
      };
    }

    function shortLabel(value, width, size) {
      const full = String(value || '');
      if (textWidth(full, size) <= width) return full;
      let label = '';
      for (const ch of full) {
        if (textWidth(label + ch, size) + size > width) break;
        label += ch;
      }
      return label + '…';
    }

    function textWidth(text, size) {
      let width = 0;
      for (const ch of String(text || "")) width += /[\u4e00-\u9fff]/.test(ch) ? size : size * 0.56;
      return width;
    }

    function classKeyOf(value) {
      if (!value) return "";
      if (typeof value === "string") return value;
      return value.class_name || value.entity_key || value.className || value.id || "";
    }

    function cardinalityLabel(value) {
      const raw = String(value || "").trim();
      if (!raw) return "";
      const lower = raw.toLowerCase();
      if (lower.includes("many_to_many") || lower === "m:n" || lower === "n:m") return "N:M";
      if (lower.includes("one_to_many") || lower === "1:n") return "1:N";
      if (lower.includes("many_to_one") || lower === "n:1") return "N:1";
      if (lower.includes("one_to_one") || lower === "1:1") return "1:1";
      if (lower.includes("many")) return "1:N";
      return raw;
    }

    const scene = computed(() => {
      const specs = new Map();
      const groups = new Map();
      for (const cls of classes.value) {
        if (!groups.has(cls.domainKey)) groups.set(cls.domainKey, []);
        groups.get(cls.domainKey).push(cls);
      }
      // 所有域按实际对象数分配空间；换行以整行最高域为准。
      let area = 0, widest = 0;
      for (const [key, list] of groups) {
        const cols = Math.ceil(Math.sqrt(list.length * 0.65));
        const w = Math.max(200, cols * 106 + 30);
        const h = 54 + Math.ceil(list.length / cols) * 42;
        specs.set(key, { cols, w, h });
        area += (w + 28) * (h + 28);
        widest = Math.max(widest, w);
      }
      const shelf = Math.max(920, widest, Math.sqrt(area * 1.55));
      let x = 0, y = 0, rowHeight = 0, used = 0;
      for (const box of specs.values()) {
        if (x && x + box.w > shelf) {
          y += rowHeight + 28;
          x = rowHeight = 0;
        }
        box.x = x + box.w / 2;
        box.y = y + box.h / 2;
        used = Math.max(used, x + box.w);
        x += box.w + 28;
        rowHeight = Math.max(rowHeight, box.h);
      }
      for (const box of specs.values()) {
        box.x -= used / 2;
        box.y -= (y + rowHeight) / 2;
      }

      const clusters = [];
      const classDots = [];
      const classScreen = new Map();
      const activeTable = selectedTableKey.value;
      const activeClass = selectedClassName.value;
      let minBoxX = -470;
      let maxBoxX = 470;
      let minBoxY = -460;
      let maxBoxY = 460;

      for (const [key, list] of groups) {
        const domain = domainMap.value.get(key) || domainMap.value.get("__ungrouped__");
        const color = domain?.color || "#64748b";
        const spec = specs.get(key);
        const { cols, h } = spec;
        minBoxX = Math.min(minBoxX, spec.x - spec.w / 2);
        maxBoxX = Math.max(maxBoxX, spec.x + spec.w / 2);
        minBoxY = Math.min(minBoxY, spec.y - h / 2);
        maxBoxY = Math.max(maxBoxY, spec.y + h / 2);
        const corners = [
          [spec.x - spec.w / 2, spec.y - h / 2],
          [spec.x + spec.w / 2, spec.y - h / 2],
          [spec.x + spec.w / 2, spec.y + h / 2],
          [spec.x - spec.w / 2, spec.y + h / 2],
        ].map(([x, y]) => projPoint(x, y, 0));
        const minX = Math.min(...corners.map((p) => p.x));
        const maxX = Math.max(...corners.map((p) => p.x));
        const minY = Math.min(...corners.map((p) => p.y));
        const labelText = `${domain?.name || key} · ${list.length}`;
        const labelWidth = Math.max(58, 26 + textWidth(labelText, 9.2));
        clusters.push({
          key,
          name: domain?.name || key,
          count: list.length,
          color,
          fill: color + "30",
          tint: color + "33",
          points: corners.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" "),
          labelX: Math.max(minX, Math.min(maxX, minX + 4)),
          labelY: minY + 2,
          labelWidth,
        });
        const cellW = (spec.w - 22) / cols;
        list.forEach((cls, index) => {
          const col = index % cols;
          const row = Math.floor(index / cols);
          const lx = spec.x - spec.w / 2 + 11 + (col + 0.5) * cellW;
          const ly = spec.y - h / 2 + 48 + row * 42;
          const p = projPoint(lx, ly, 0);
          const dot = {
            className: cls.className,
            label: cls.alias || cls.className,
            caption: shortLabel(cls.alias || cls.className, 53, 7),
            color,
            x: Number(p.x.toFixed(1)),
            y: Number(p.y.toFixed(1)),
            active: activeClass === cls.className,
          };
          classDots.push(dot);
          classScreen.set(cls.className, dot);
        });
      }

      const lower = plate(minBoxX - 26, maxBoxX + 26, minBoxY - 26, maxBoxY + 26);
      const count = tables.value.length;
      const cols = Math.max(1, Math.min(count, Math.ceil(Math.sqrt(count * 1.1))));
      const rows = Math.max(1, Math.ceil(count / cols));
      const halfW = Math.max(200, cols * 72 + 24);
      const halfH = Math.max(110, rows * 48);
      const expandedCount = tables.value.find(t => t.key === selectedTableKey.value)?.fields.length || 0;
      const base = plate(-halfW, halfW, -halfH, halfH);
      const offset = flattened.value ? (lower.top + lower.bottom - base.top - base.bottom) / 2
        : lower.top - 76 - Math.ceil(expandedCount / 2) * 15 - base.bottom;
      const dx = flattened.value ? (lower.left - 72 - base.right) / PROJ_CAM.scale : 0;
      const upper = plate(dx - halfW, dx + halfW, -halfH, halfH, offset);
      const tableScreen = new Map();
      const sourceDots = tables.value.map((table, index) => {
        const col = index % cols;
        const row = Math.floor(index / cols);
        const lx = (col - (cols - 1) / 2) * 144;
        const ly = (row - (rows - 1) / 2) * 96;
        const p = projPoint(lx + dx, ly, offset);
        const dot = {
          key: table.key,
          label: table.alias || table.tableName,
          caption: shortLabel(table.alias || table.tableName, 70, 7.2),
          x: Number(p.x.toFixed(1)),
          y: Number(p.y.toFixed(1)),
          active: activeTable === table.key,
        };
        tableScreen.set(table.key, dot);
        return dot;
      });

      const mapWires = [];
      const seenWires = new Set();
      for (const table of tables.value) {
        const start = tableScreen.get(table.key);
        if (!start) continue;
        const targets = new Set();
        for (const field of table.fields) {
          for (const mapping of field.mappings || []) {
            if (mapping.className) targets.add(mapping.className);
          }
        }
        for (const className of targets) {
          const end = classScreen.get(className);
          if (!end) continue;
          const key = `${table.key}=>${className}`;
          if (seenWires.has(key)) continue;
          seenWires.add(key);
          const active = activeTable === table.key || activeClass === className;
          const midY = (start.y + end.y) / 2;
          const danger = table.fields.some(f => f.state === 'conflict' && f.mappings?.some(m => m.className === className));
          mapWires.push({
            key, tableKey: table.key, className, danger,
            duration: 1 / (60 * 0.0028 * (danger ? 0.55 : 0.4)),
            d: `M ${start.x} ${start.y} C ${start.x} ${midY}, ${end.x} ${midY}, ${end.x} ${end.y}`,
            color: active ? "#6366f1" : "#a5b4fc",
            opacity: active ? 0.72 : 0.22,
            width: active ? 1.3 : 0.9,
          });
        }
      }

      const relationWires = [];
      const relationTags = [];
      rawRelations.value.forEach((rel, index) => {
        const fromKey = classKeyOf(rel.from_class || rel.source_class || rel.source || rel.from || rel.subject || rel.tail);
        const toKey = classKeyOf(rel.to_class || rel.target_class || rel.target || rel.to || rel.object || rel.head);
        const from = classScreen.get(fromKey);
        const to = classScreen.get(toKey);
        if (!from || !to || fromKey === toKey) return;
        const mx = (from.x + to.x) / 2;
        const my = (from.y + to.y) / 2 + 12;
        relationWires.push({
          key: String(rel.relationship_key || rel.id || index),
          d: `M ${from.x} ${from.y} Q ${mx.toFixed(1)} ${my.toFixed(1)}, ${to.x} ${to.y}`,
        });
        const label = cardinalityLabel(rel.cardinality || rel.relation_type || rel.cardinality_label || "");
        if (label && relationTags.length < 36) {
          relationTags.push({
            key: String(rel.relationship_key || rel.id || index),
            label,
            x: Number(((from.x + 2 * mx + to.x) / 4).toFixed(1)),
            y: Number(((from.y + 2 * (my + 8) + to.y) / 4).toFixed(1)),
          });
        }
      });

      const expandedFields = [];
      const activeSource = activeTable ? tables.value.find((table) => table.key === activeTable) : null;
      const activeDot = activeTable ? tableScreen.get(activeTable) : null;
      if (activeSource && activeDot) {
        activeSource.fields.forEach((field, index) => {
          const col = index % 2;
          const row = Math.floor(index / 2);
          expandedFields.push({
            key: field.key,
            fieldKey: field.key,
            tableKey: activeSource.key,
            name: field.name,
            label: field.name || field.alias || "",
            mapped: field.state === "mapped",
            x: Number((activeDot.x - 72 + col * 74).toFixed(1)),
            y: Number((activeDot.y + 22 + row * 15).toFixed(1)),
            w: 70,
            h: 13,
          });
        });
      }

      const sourceTagPoint = { x: PROJ_CAM.cx + dx * PROJ_CAM.scale, y: upper.top - 6 };
      const ontologyTagPoint = { x: lower.left, y: lower.top };
      const ontologyTagText = t("dgov.canvas.ontologyLayer");
      const left = Math.min(upper.left, lower.left) - 80;
      const right = Math.max(upper.right, lower.right) + 90;
      const top = Math.min(upper.top, lower.top) - 42;
      const bottom = Math.max(lower.bottom, upper.bottom + Math.ceil(expandedCount / 2) * 15 + 22);
      return {
        viewBox: `${left} ${top} ${right - left} ${bottom + 30 - top}`,
        plates: { lower: lower.points, upper: upper.points },
        clusters,
        tables: sourceDots,
        classes: classDots,
        expandedFields,
        mapWires,
        relationWires,
        relationTags,
        layerTags: {
          source: { x: Number(sourceTagPoint.x.toFixed(1)), y: Number((sourceTagPoint.y - 12).toFixed(1)) },
          ontology: {
            x: Number(ontologyTagPoint.x.toFixed(1)),
            y: Number((ontologyTagPoint.y - 16).toFixed(1)),
            width: Number((20 + textWidth(ontologyTagText, 9.4)).toFixed(1)),
          },
        },
      };
    });

    const stageStyle = computed(() => ({
      transform: `translate(${pan.value.x}px, ${pan.value.y}px) scale(${scale.value})`,
      transformOrigin: "50% 45%",
    }));

    const kindChips = computed(() => {
      const counts = { direct: 0, date_format: 0, type_cast: 0, identity: 0, unmapped: 0 };
      for (const table of tables.value) {
        for (const field of table.fields) {
          if (!field.kind || field.state === "unmapped") counts.unmapped += 1;
          else if (Object.prototype.hasOwnProperty.call(counts, field.kind)) counts[field.kind] += 1;
          else counts.direct += 1;
        }
      }
      return [
        { key: "all", label: t("dgov.canvas.kindAll"), count: totalFields.value, color: "#64748b" },
        { key: "direct", label: t("dgov.canvas.kindDirect"), count: counts.direct, color: KIND_COLORS.direct },
        { key: "date_format", label: t("dgov.canvas.kindDateFormat"), count: counts.date_format, color: KIND_COLORS.date_format },
        { key: "type_cast", label: t("dgov.canvas.kindTypeCast"), count: counts.type_cast, color: KIND_COLORS.type_cast },
        { key: "identity", label: t("dgov.canvas.kindIdentity"), count: counts.identity, color: KIND_COLORS.identity },
        { key: "unmapped", label: t("dgov.canvas.kindUnmapped"), count: counts.unmapped, color: "#94a3b8" },
      ];
    });

    const lineageTable = computed(() => {
      const selected = tables.value.find((table) => table.key === selectedTableKey.value);
      return selected || tables.value[0] || null;
    });

    const lineageClass = computed(() => {
      const table = lineageTable.value;
      if (!table) return null;
      const mappedClass = table.fields.map((field) => field.className).find(Boolean);
      const className = mappedClass || table.tableName;
      return classes.value.find((cls) => cls.className === className)
        || classes.value.find((cls) => cls.className === table.tableName)
        || null;
    });

    const focusObject = computed(() => {
      const named = classes.value.find((cls) => cls.className === focusObjectName.value);
      if (named) return named;
      return lineageClass.value || classes.value[0] || null;
    });

    const focusObjectList = computed(() => {
      const keyword = objectFocusSearch.value.trim().toLowerCase();
      if (!keyword) return classes.value;
      return classes.value.filter((cls) => {
        if (`${cls.alias || ""} ${cls.className}`.toLowerCase().includes(keyword)) return true;
        return cls.attributes.some((attr) => `${attr.alias || ""} ${attr.name}`.toLowerCase().includes(keyword));
      });
    });

    const focusObjectSources = computed(() => {
      const cls = focusObject.value;
      const map = new Map();
      for (const attr of cls?.attributes || []) {
        const mapping = attr.mapping;
        if (!mapping?.table) continue;
        const key = mapping.table.key;
        if (!map.has(key)) map.set(key, { key, tableName: mapping.table.alias || mapping.table.tableName, rawName: mapping.table.tableName, count: 0 });
        map.get(key).count += 1;
      }
      return [...map.values()];
    });

    const focusObjectStats = computed(() => {
      const cls = focusObject.value;
      const attrs = cls?.attributes || [];
      const mapped = attrs.filter((attr) => attr.state === "mapped").length;
      const unmapped = attrs.filter((attr) => attr.state === "unmapped").length;
      const system = attrs.filter((attr) => attr.state === "system").length;
      return { total: attrs.length, mapped, unmapped, system, sources: focusObjectSources.value.length };
    });

    const lineageTableRows = computed(() => {
      const table = lineageTable.value;
      if (!table) return [];
      return table.fields
        .map((field, index) => ({
          ...field,
          rowY: 60 + 68 + index * 24 + 12,
          targetAlias: field.attrAlias || field.attrName || "",
          hasTarget: Boolean(field.attrName),
        }))
        .filter((field) => !onlyUnresolved.value || field.pending);
    });

    const lineageAttrRows = computed(() => {
      const cls = lineageClass.value;
      if (!cls) return [];
      return cls.attributes.map((attribute, index) => ({
        ...attribute,
        rowY: 60 + 68 + index * 24 + 12,
      }));
    });

    const lineagePosition = computed(() => {
      const index = tables.value.findIndex((table) => table.key === (lineageTable.value?.key || ""));
      return { index: Math.max(0, index), total: tables.value.length };
    });

    const lineageWires = computed(() => {
      const rows = lineageTableRows.value;
      const attrs = lineageAttrRows.value;
      const table = lineageTable.value;
      const cls = lineageClass.value;
      if (!table || !cls) return [];
      const attrIndex = new Map(attrs.map((attr) => [attr.name, attr]));
      const wires = [];
      for (const field of rows) {
        const mappings = field.mappings || [];
        for (const mapping of mappings) {
          if (mapping.className !== cls.className) continue;
          const attr = attrIndex.get(mapping.attrName);
          if (!attr) continue;
          const x1 = 304;
          const y1 = field.rowY;
          const x2 = 380;
          const y2 = attr.rowY;
          const mid = (x1 + x2) / 2;
          wires.push({
            key: `${field.key}::${mapping.className}::${mapping.attrName}`,
            field,
            attr,
            defId: mapping.defId || "",
            kind: mapping.kind,
            kindLabel: mapping.kindLabel,
            fieldName: field.name,
            targetLabel: `${cls.alias || cls.className}.${attr.alias || attr.name}`,
            d: `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`,
            color: mapping.kind === "direct" ? "#818cf8" : "#0ea5e9",
            label: mapping.kindLabel && mapping.kindLabel !== "直接映射" ? mapping.kindLabel : "",
            labelX: mid,
            labelY: (y1 + y2) / 2 - 4,
            menuX: mid + 14,
            menuY: Math.max(84, (y1 + y2) / 2 - 26),
          });
        }
      }
      return wires;
    });

    const planeStats = computed(() => {
      const objects = new Map(classes.value.map(c => [c.className, { tables: new Set(), modes: new Set(), empty: !c.attributes.length }]));
      const ignored = new Set();
      for (const def of definitions.value) {
        if (!def) continue;
        const sources = (def.source_fields?.length ? def.source_fields : [def.source]).filter(s => s?.table_name && s.datasource_id != null);
        const kind = normalizeKind(def);
        if (kind === "ignored" || def.status === "ignored") {
          for (const s of sources) ignored.add(`${s.datasource_id}::${s.table_name}::${s.field_name}`);
          continue;
        }
        if (kind === "unresolved") continue;
        for (const target of def.targets?.length ? def.targets : [def.target]) {
          const obj = objects.get(target?.class_name || target?.entity_key);
          if (!obj) continue;
          for (const s of sources) obj.tables.add(`${s.datasource_id}::${s.table_name.toLowerCase()}`);
          if (sources.length > 1 || ["merge", "concat", "coalesce"].includes(kind)) obj.modes.add("merge");
          if (kind === "split") obj.modes.add("split");
          if (kind === "derive" || kind === "expression") obj.modes.add("derive");
        }
      }
      const counts = { merge: 0, split: 0, create: 0, derive: 0, excluded: 0, unbuilt: 0 };
      for (const obj of objects.values()) {
        if (obj.tables.size > 1) obj.modes.add("merge");
        if (!obj.tables.size && obj.empty) counts.create++;
        for (const mode of obj.modes) counts[mode]++;
      }
      for (const table of tables.value) {
        if (!["include", "exclude"].includes(table.scopeState)) {
          counts.excluded = counts.unbuilt = "—";
          break;
        }
        if (table.scopeState === "exclude") counts.excluded++;
        else if (!table.fields.some(f => f.state === "mapped" || ignored.has(f.key))) counts.unbuilt++;
      }
      return counts;
    });

    const treeDomains = computed(() => {
      const keyword = treeSearch.value.trim().toLowerCase();
      const domainOrder = [];
      for (const domain of rawDomains.value || []) {
        const key = String(domain.domain_key || domain.key || domain.id || "").trim();
        if (key && domainMap.value.has(key) && !domainOrder.includes(key)) domainOrder.push(key);
      }
      if (classes.value.some((cls) => cls.domainKey === "__ungrouped__")) domainOrder.push("__ungrouped__");
      const result = [];
      for (const key of domainOrder) {
        const domain = domainMap.value.get(key) || domainMap.value.get("__ungrouped__");
        const list = classes.value.filter((cls) => cls.domainKey === key).filter((cls) => {
          if (!keyword) return true;
          if ((cls.className || "").toLowerCase().includes(keyword)) return true;
          if ((cls.alias || "").toLowerCase().includes(keyword)) return true;
          return cls.attributes.some((attr) =>
            (attr.name || "").toLowerCase().includes(keyword)
            || (attr.alias || "").toLowerCase().includes(keyword),
          );
        });
        if (!list.length && keyword) continue;
        result.push({
          key,
          name: domain.name,
          color: domain.color,
          classes: list,
          attributeCount: list.reduce((sum, cls) => sum + cls.attributes.length, 0),
        });
      }
      return result;
    });

    const activeTable = computed(() => {
      const selected = selectedTableKey.value || focusedFieldKey.value.split("::").slice(0, 2).join("::");
      if (!selected) return null;
      return tables.value.find((table) => table.key === selected) || null;
    });

    const canvasStyle = computed(() => ({
      transform: `translate(${pan.value.x}px, ${pan.value.y}px) rotateX(55deg) rotateZ(-27deg) scale(${scale.value})`,
      transformOrigin: "center center",
    }));

    function toggleSet(target, key) {
      const next = new Set(target.value);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      target.value = next;
    }

    function toggleQueueGroup(key) {
      toggleSet(openQueueGroups, key);
    }

    function toggleTable(key) {
      toggleSet(openTables, key);
      if (!openTables.value.has(key)) {
        const next = new Set(openTables.value);
        next.add(key);
        openTables.value = next;
      }
    }

    function toggleDomain(key) {
      toggleSet(openDomains, key);
    }

    function toggleObject(className) {
      toggleSet(openObjects, className);
    }

    function selectTable(key) {
      selectedTableKey.value = selectedTableKey.value === key ? "" : key;
      selectedClassName.value = "";
      focusedAttrKey.value = "";
      if (selectedTableKey.value) {
        focusedFieldKey.value = "";
        const table = tables.value.find((item) => item.key === selectedTableKey.value);
        if (table) {
          if (!openQueueGroups.value.has(String(table.sourceId))) {
            const next = new Set(openQueueGroups.value);
            next.add(String(table.sourceId));
            openQueueGroups.value = next;
          }
        }
      }
    }

    function selectObject(className) {
      selectedClassName.value = selectedClassName.value === className ? "" : className;
      selectedTableKey.value = "";
      focusedFieldKey.value = "";
      if (selectedClassName.value) {
        focusedAttrKey.value = "";
        const cls = classByName.value.get(selectedClassName.value);
        if (cls) {
          if (!openDomains.value.has(cls.domainKey)) {
            const next = new Set(openDomains.value);
            next.add(cls.domainKey);
            openDomains.value = next;
          }
          if (!openObjects.value.has(cls.className)) {
            const next = new Set(openObjects.value);
            next.add(cls.className);
            openObjects.value = next;
          }
        }
      }
    }

    function focusField(table, field) {
      selectedWireKey.value = "";
      pendingDelete.value = "";
      mappingPickKey.value = "";
      selectedTableKey.value = table.key;
      focusedFieldKey.value = field.key;
      focusedAttrKey.value = "";
      if (!openTables.value.has(table.key)) {
        const next = new Set(openTables.value);
        next.add(table.key);
        openTables.value = next;
      }
      if (field.className) {
        selectedClassName.value = field.className;
        const cls = classByName.value.get(field.className);
        if (cls) {
          if (!openDomains.value.has(cls.domainKey)) {
            const next = new Set(openDomains.value);
            next.add(cls.domainKey);
            openDomains.value = next;
          }
          if (!openObjects.value.has(cls.className)) {
            const next = new Set(openObjects.value);
            next.add(cls.className);
            openObjects.value = next;
          }
        }
      }
    }

    function focusAttribute(cls, attribute) {
      if (mappingPickKey.value) {
        const pickKey = mappingPickKey.value;
        const tableKey = pickKey.split("::").slice(0, 2).join("::");
        const table = tables.value.find((item) => item.key === tableKey);
        const field = table?.fields.find((item) => item.key === pickKey);
        mappingPickKey.value = "";
        if (table && field) {
          void createMapping(table, field, cls, attribute);
          return;
        }
      }
      selectedWireKey.value = "";
      pendingDelete.value = "";
      focusedAttrKey.value = attribute.key;
      focusedFieldKey.value = "";
      if (attribute.mapping) {
        selectedTableKey.value = attribute.mapping.table.key;
        selectedClassName.value = cls.className;
        const table = attribute.mapping.table;
        if (!openQueueGroups.value.has(String(table.sourceId))) {
          const next = new Set(openQueueGroups.value);
          next.add(String(table.sourceId));
          openQueueGroups.value = next;
        }
        if (!openTables.value.has(table.key)) {
          const next = new Set(openTables.value);
          next.add(table.key);
          openTables.value = next;
        }
      }
    }

    const allDomains = computed(() => {
      const list = [];
      const seen = new Set();
      for (const domain of rawDomains.value || []) {
        const key = String(domain.domain_key || domain.key || domain.id || "").trim();
        if (!key || seen.has(key)) continue;
        seen.add(key);
        list.push({ key, name: domain.name_zh || domain.name || key });
      }
      if (classes.value.some((cls) => cls.domainKey === "__ungrouped__") && !seen.has("__ungrouped__")) {
        list.push({ key: "__ungrouped__", name: "未分域对象" });
      }
      return list;
    });

    const pickHint = computed(() => {
      if (!mappingPickKey.value) return "";
      const tableKey = mappingPickKey.value.split("::").slice(0, 2).join("::");
      const table = tables.value.find((item) => item.key === tableKey);
      const field = table?.fields.find((item) => item.key === mappingPickKey.value);
      if (!field) return "";
      return `${table.tableName}.${field.name}`;
    });

    const selectedWire = computed(() => {
      if (!selectedWireKey.value) return null;
      return lineageWires.value.find((wire) => wire.key === selectedWireKey.value) || null;
    });

    const activeDefinition = computed(() => {
      const id = selectedWire.value?.defId;
      if (!id) return null;
      return definitions.value.find((def) => def.id === id) || null;
    });

    function dismissMenus() {
      selectedWireKey.value = "";
      pendingDelete.value = "";
      cardMenu.value = "";
    }

    function toggleCardMenu(key) {
      cardMenu.value = cardMenu.value === key ? "" : key;
    }

    function setMappingFocus(mode) {
      if (mode !== "table" && mode !== "object") return;
      if (mode === "object") {
        const available = classes.value.some((cls) => cls.className === focusObjectName.value);
        focusObjectName.value = available
          ? focusObjectName.value
          : (lineageClass.value?.className || classes.value[0]?.className || "");
      }
      mappingFocus.value = mode;
      dismissMenus();
    }

    function focusObjectByClass(className) {
      if (!className) return;
      focusObjectName.value = className;
      cardMenu.value = "";
    }

    function startFieldDrag(table, field, event) {
      if (saving.value) return;
      dragState.value = { tableKey: table.key, fieldKey: field.key, tableName: table.tableName };
      selectedWireKey.value = "";
      pendingDelete.value = "";
      try {
        event.dataTransfer.effectAllowed = "copy";
        event.dataTransfer.setData("text/plain", field.key);
      } catch {
        // drag data may be unavailable in some hosts
      }
    }

    function endFieldDrag() {
      dragState.value = null;
      dropTargetKey.value = "";
    }

    function onAttrDragOver(cls, attribute) {
      if (!dragState.value || saving.value) return;
      if (attribute.system) {
        dropTargetKey.value = "";
        return;
      }
      dropTargetKey.value = attribute.key;
    }

    function onAttrDragLeave(attribute) {
      if (dropTargetKey.value === attribute.key) dropTargetKey.value = "";
    }

    function buildDefinition(table, field, cls, attribute, kind = "direct") {
      const safe = (text) => String(text || "").replace(/[^A-Za-z0-9_\-]/g, "_");
      const defId = `map_${safe(table.tableName)}_${safe(field.name)}_${safe(cls.className)}_${safe(attribute.name)}`.slice(0, 140);
      const fieldInfo = {
        datasource_id: table.sourceId,
        table_name: table.tableName,
        field_name: field.name,
        field_type: field.type || null,
      };
      return {
        id: defId,
        source: { ...fieldInfo },
        source_fields: [{ ...fieldInfo }],
        target: {
          entity_key: cls.className,
          class_name: cls.className,
          class_alias: cls.alias || cls.className,
          attribute_name: attribute.name,
          attribute_alias: attribute.alias || attribute.name,
        },
        semantic_mapping: {
          mapping_type: kind || "direct",
          confidence: 1,
          is_manual: true,
          reasoning_summary: kind === "type_cast" ? "画布整表映射自动类型转换" : "画布拖拽建立直接映射",
        },
      };
    }

    async function putDefinitions(list) {
      if (!ontologyId.value) throw new Error(t("dgov.canvas.noOntology"));
      await ensureSession();
      return dgRequest(`/v1/ontology/${ontologyId.value}/mapping-definitions?project_id=${ss.projectId}`, {
        method: "PUT",
        body: JSON.stringify({ mapping_definitions: list }),
      });
    }

    async function createMapping(table, field, cls, attribute) {
      if (!table || !field || !attribute || saving.value) return false;
      if (attribute.system) {
        notify?.({ kind: "info", text: t("dgov.canvas.systemAttrLocked") });
        return false;
      }
      if ((field.mappings || []).some((item) => item.className === cls.className && item.attrName === attribute.name)) {
        notify?.({ kind: "info", text: t("dgov.canvas.mappingExists") });
        return false;
      }
      const definition = buildDefinition(table, field, cls, attribute);
      saving.value = true;
      try {
        await putDefinitions([definition]);
        notify?.({
          kind: "success",
          text: t("dgov.canvas.mappingCreated", {
            field: `${table.tableName}.${field.name}`,
            target: `${cls.alias || cls.className}.${attribute.alias || attribute.name}`,
          }),
        });
        focusedFieldKey.value = field.key;
        focusedAttrKey.value = attribute.key;
        selectedTableKey.value = table.key;
        selectedClassName.value = cls.className;
        await loadData();
        return true;
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.mappingCreateFailed", { error: err?.message || String(err) }) });
        return false;
      } finally {
        saving.value = false;
      }
    }

    async function dropOnAttribute(cls, attribute) {
      const draggingState = dragState.value;
      dragState.value = null;
      dropTargetKey.value = "";
      if (!draggingState || saving.value) return;
      const table = tables.value.find((item) => item.key === draggingState.tableKey);
      const field = table?.fields.find((item) => item.key === draggingState.fieldKey);
      if (!table || !field) return;
      await createMapping(table, field, cls, attribute);
    }

    function onNewAttrDragOver(cls) {
      if (!dragState.value || saving.value) return;
      dropTargetKey.value = "new-attr";
    }

    function onNewAttrDragLeave() {
      if (dropTargetKey.value === "new-attr") dropTargetKey.value = "";
    }

    function dropOnNewAttribute(cls) {
      const draggingState = dragState.value;
      dragState.value = null;
      dropTargetKey.value = "";
      if (!draggingState || saving.value || !cls) return;
      const table = tables.value.find((item) => item.key === draggingState.tableKey);
      const field = table?.fields.find((item) => item.key === draggingState.fieldKey);
      if (!table || !field) return;
      mapFieldToNewAttribute(table, field, cls);
    }

    function startMappingPick(field) {
      if (saving.value || !field) return;
      selectedWireKey.value = "";
      pendingDelete.value = "";
      mappingPickKey.value = mappingPickKey.value === field.key ? "" : field.key;
    }

    async function removeMappingDefs(defIds, successText) {
      const ids = (defIds || []).filter(Boolean);
      if (!ids.length || saving.value || !ontologyId.value) return;
      saving.value = true;
      try {
        for (const id of ids) {
          await dgRequest(
            `/v1/ontology/${ontologyId.value}/mapping-definitions/${encodeURIComponent(id)}?project_id=${ss.projectId}`,
            { method: "DELETE" },
          );
        }
        notify?.({ kind: "success", text: successText });
        selectedWireKey.value = "";
        pendingDelete.value = "";
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.mappingRemoveFailed", { error: err?.message || String(err) }) });
      } finally {
        saving.value = false;
      }
    }

    function askRemoveField(field) {
      if (saving.value) return;
      const ids = (field.mappings || []).map((item) => item.defId).filter(Boolean);
      if (!ids.length) return;
      if (pendingDelete.value !== `field:${field.key}`) {
        pendingDelete.value = `field:${field.key}`;
        return;
      }
      void removeMappingDefs(ids, t("dgov.canvas.mappingRemoved", { field: field.name }));
    }

    function loadMappingDraft(def) {
      const sm = def?.semantic_mapping || {};
      mappingForm.kind = normalizeKind(def);
      mappingForm.inputFormat = sm.input_format || "";
      mappingForm.outputFormat = sm.output_format || "";
      mappingForm.emptyValues = sm.empty_values || "";
      mappingForm.enumJson = sm.enum_mappings && typeof sm.enum_mappings === "object" ? JSON.stringify(sm.enum_mappings, null, 2) : "{}";
      mappingForm.defaultValue = sm.default !== undefined && sm.default !== null ? String(sm.default) : "";
      mappingForm.pattern = sm.pattern || "";
      mappingForm.group = String(sm.group ?? 0);
      mappingForm.error = "";
      mappingForm.saving = false;
      formSnapshot.value = mappingSnapshot();
    }

    function selectWire(wire) {
      if (!canLeaveMapping()) return;
      if (pendingDelete.value) pendingDelete.value = "";
      selectedWireKey.value = selectedWireKey.value === wire.key ? "" : wire.key;
      if (selectedWireKey.value) loadMappingDraft(activeDefinition.value);
    }

    function setMappingDraftKind(kind) {
      if (!kind || mappingForm.saving) return;
      mappingForm.kind = kind;
      mappingForm.error = "";
    }

    async function saveMappingSettings() {
      const def = activeDefinition.value;
      if (!def || saving.value || mappingForm.saving) return;
      const updated = JSON.parse(JSON.stringify(def));
      const sm = { ...(updated.semantic_mapping || {}) };
      sm.mapping_type = mappingForm.kind || "direct";
      sm.is_manual = true;
      sm.reasoning_summary = `画布手工改为${kindLabel(sm.mapping_type)}`;
      for (const key of ["input_format", "output_format", "empty_values", "enum_mappings", "pattern", "group", "default"]) delete sm[key];
      try {
        if (sm.mapping_type === "date_format") {
          const input = String(mappingForm.inputFormat || "").trim();
          const output = String(mappingForm.outputFormat || "").trim();
          if (input) sm.input_format = input;
          if (output) sm.output_format = output;
        } else if (sm.mapping_type === "null_normalize") {
          const empty = String(mappingForm.emptyValues || "").trim();
          if (!empty) throw new Error(t("dgov.canvas.paramsRequired"));
          sm.empty_values = empty;
        } else if (sm.mapping_type === "enum_map") {
          let parsed;
          try { parsed = JSON.parse(mappingForm.enumJson || "{}"); } catch { throw new Error(t("dgov.canvas.enumInvalid")); }
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || !Object.keys(parsed).length) throw new Error(t("dgov.canvas.enumInvalid"));
          sm.enum_mappings = parsed;
          const fallback = String(mappingForm.defaultValue || "").trim();
          if (fallback) sm.default = fallback;
        } else if (sm.mapping_type === "regex_extract") {
          const pattern = String(mappingForm.pattern || "").trim();
          if (!pattern) throw new Error(t("dgov.canvas.patternRequired"));
          sm.pattern = pattern;
          const group = Number(mappingForm.group || 0);
          sm.group = Number.isFinite(group) && group >= 0 ? Math.floor(group) : 0;
          const fallback = String(mappingForm.defaultValue || "").trim();
          if (fallback) sm.default = fallback;
        }
        updated.semantic_mapping = sm;
        mappingForm.error = "";
        mappingForm.saving = true;
        await putDefinitions([updated]);
        notify?.({ kind: "success", text: t("dgov.canvas.mappingSettingsSaved", { kind: kindLabel(sm.mapping_type) }) });
        selectedWireKey.value = "";
        await loadData();
      } catch (err) {
        mappingForm.error = err?.message || String(err);
      } finally {
        mappingForm.saving = false;
      }
    }

    async function changeMappingKind(kind) {
      const wire = selectedWire.value;
      const def = activeDefinition.value;
      if (!wire || !def || saving.value) return;
      if (normalizeKind(def) === kind) {
        dismissMenus();
        return;
      }
      const updated = JSON.parse(JSON.stringify(def));
      updated.semantic_mapping = {
        ...(updated.semantic_mapping || {}),
        mapping_type: kind,
        is_manual: true,
        reasoning_summary: `画布手工改为${kindLabel(kind)}`,
      };
      saving.value = true;
      try {
        await putDefinitions([updated]);
        notify?.({ kind: "success", text: t("dgov.canvas.mappingKindChanged", { kind: kindLabel(kind) }) });
        selectedWireKey.value = "";
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.mappingKindFailed", { error: err?.message || String(err) }) });
      } finally {
        saving.value = false;
      }
    }

    async function changeFieldKind(field, kind) {
      if (saving.value) return;
      const defId = field.mappings?.[0]?.defId;
      if (!defId) return;
      const def = definitions.value.find((item) => item.id === defId);
      if (!def) return;
      if (normalizeKind(def) === kind) return;
      const updated = JSON.parse(JSON.stringify(def));
      updated.semantic_mapping = {
        ...(updated.semantic_mapping || {}),
        mapping_type: kind,
        is_manual: true,
        reasoning_summary: `画布手工改为${kindLabel(kind)}`,
      };
      saving.value = true;
      try {
        await putDefinitions([updated]);
        notify?.({ kind: "success", text: t("dgov.canvas.mappingKindChanged", { kind: kindLabel(kind) }) });
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.mappingKindFailed", { error: err?.message || String(err) }) });
      } finally {
        saving.value = false;
      }
    }

    function removeSelectedWire() {
      const def = activeDefinition.value;
      const wire = selectedWire.value;
      if (!def || !wire || saving.value) return;
      if (pendingDelete.value !== `wire:${wire.key}`) {
        pendingDelete.value = `wire:${wire.key}`;
        return;
      }
      void removeMappingDefs([def.id], t("dgov.canvas.mappingRemoved", { field: wire.fieldName }));
    }

    // 不以刷新冒充保存。待平台投影绑定工作稿具名操作后，接入批量提交、版本冲突检查和回读。
    const formSnapshot = ref('');
    function mappingSnapshot() {
      const { error, saving, ...params } = mappingForm;
      return JSON.stringify(params);
    }
    const hasFormChanges = computed(() => Boolean(selectedWireKey.value && formSnapshot.value && mappingSnapshot() !== formSnapshot.value));
    function canLeaveMapping() {
      return !mappingForm.saving && (!hasFormChanges.value || window.confirm('映射设置尚未应用，确定放弃修改？'));
    }
    function warnOnLeave(event) {
      if (!hasFormChanges.value) return;
      event.preventDefault();
      event.returnValue = '';
    }

    function openNewDomain() {
      pendingDelete.value = "";
      selectedWireKey.value = "";
      mappingPickKey.value = "";
      formError.value = "";
      editing.value = { kind: "", key: "" };
      dialog.value = "domain";
      form.value = {
        domain_key: "",
        name: "",
        color: "#6366f1",
        description: "",
      };
    }

    function openNewClass(domainKey) {
      pendingDelete.value = "";
      selectedWireKey.value = "";
      mappingPickKey.value = "";
      formError.value = "";
      editing.value = { kind: "", key: "" };
      const initialDomain = domainKey
        || (selectedClassName.value && classByName.value.get(selectedClassName.value)?.domainKey)
        || lineageClass.value?.domainKey
        || allDomains.value[0]?.key
        || "";
      dialog.value = "class";
      form.value = {
        class_name: "",
        class_alias: "",
        domain: initialDomain,
        description: "",
      };
    }

    function openNewAttribute(className) {
      pendingDelete.value = "";
      selectedWireKey.value = "";
      mappingPickKey.value = "";
      formError.value = "";
      editing.value = { kind: "", key: "" };
      const initialClass = className
        || selectedClassName.value
        || lineageClass.value?.className
        || focusedAttrKey.value.split("::")[0]
        || classes.value[0]?.className
        || "";
      dialog.value = "attribute";
      form.value = {
        className: initialClass,
        name: "",
        alias: "",
        type: "string",
        description: "",
        nullable: true,
      };
    }

    function rawDomainOf(domainKey) {
      return (rawDomains.value || []).find((item) => String(item.domain_key || item.id || "") === String(domainKey)) || null;
    }

    function rawClassOf(className) {
      return (rawClasses.value || []).find((item) => String(item.class_name || item.entity_key || "") === String(className)) || null;
    }

    const attrTypeOptions = computed(() => {
      const current = String(form.value?.type || "").trim();
      return current && !ATTR_TYPES.includes(current) ? [current, ...ATTR_TYPES] : ATTR_TYPES;
    });

    function openEditDomain(domainKey) {
      const key = String(domainKey || "");
      if (key === "__ungrouped__") {
        notify?.({ kind: "info", text: t("dgov.canvas.ungroupedLocked") });
        return;
      }
      const raw = rawDomainOf(key);
      if (!raw) {
        notify?.({ kind: "info", text: t("dgov.canvas.ungroupedLocked") });
        return;
      }
      pendingDelete.value = "";
      selectedWireKey.value = "";
      mappingPickKey.value = "";
      formError.value = "";
      editing.value = { kind: "domain", key };
      dialog.value = "domain";
      form.value = {
        domain_key: raw.domain_key || raw.id || key,
        name: raw.name_zh || raw.name || "",
        color: raw.color || "#6366f1",
        description: raw.description || "",
        parent_domain_id: raw.parent_domain_id ?? null,
      };
    }

    function openEditClass(className) {
      const raw = rawClassOf(className);
      if (!raw) return;
      pendingDelete.value = "";
      selectedWireKey.value = "";
      mappingPickKey.value = "";
      formError.value = "";
      editing.value = { kind: "class", key: className };
      dialog.value = "class";
      form.value = {
        class_name: raw.class_name || raw.entity_key || className,
        class_alias: raw.class_alias || raw.name_zh || className,
        domain: raw.domain || raw.domain_key || "",
        description: raw.description || "",
      };
    }

    function openEditAttribute(cls, attribute) {
      if (!cls || !attribute) return;
      if (attribute.system) {
        notify?.({ kind: "info", text: t("dgov.canvas.systemAttrLocked") });
        return;
      }
      const rawCls = rawClassOf(cls.className);
      const rawAttr = (rawCls?.attributes || []).find((item) => (item.name || item.attr_key) === attribute.name);
      if (!rawAttr) return;
      pendingDelete.value = "";
      selectedWireKey.value = "";
      mappingPickKey.value = "";
      formError.value = "";
      editing.value = { kind: "attribute", key: `${cls.className}::${attribute.name}` };
      dialog.value = "attribute";
      form.value = {
        className: cls.className,
        name: attribute.name,
        alias: rawAttr.alias || rawAttr.name_zh || attribute.alias || attribute.name,
        type: rawAttr.type || rawAttr.data_type || "string",
        description: rawAttr.description || "",
        nullable: rawAttr.nullable !== false,
      };
    }

    async function runConfirm() {
      const box = confirmBox.value;
      if (!box || confirmBusy.value) return;
      confirmBusy.value = true;
      try {
        await box.run?.();
      } catch (err) {
        const failureKey = box.failureKey || "dgov.canvas.deleteFailed";
        notify?.({ kind: "error", text: t(failureKey, { error: err?.message || String(err) }) });
      } finally {
        confirmBusy.value = false;
        confirmBox.value = null;
      }
    }

    function cancelConfirm() {
      if (confirmBusy.value) return;
      confirmBox.value = null;
    }

    function askDeleteDomain(domain) {
      if (saving.value || !ontologyId.value) return;
      if (domain.key === "__ungrouped__" || !rawDomainOf(domain.key)) {
        notify?.({ kind: "info", text: t("dgov.canvas.ungroupedLocked") });
        return;
      }
      if (classes.value.some((cls) => cls.domainKey === domain.key)) {
        notify?.({ kind: "info", text: t("dgov.canvas.domainHasClasses") });
        return;
      }
      confirmBox.value = {
        title: t("dgov.canvas.deleteDomainTitle"),
        message: t("dgov.canvas.confirmDeleteDomain", { name: domain.name }),
        confirmText: t("dgov.canvas.deleteDomainTitle"),
        danger: true,
        run: async () => {
          await dgRequest(`/v1/ontology/${ontologyId.value}/domains/${encodeURIComponent(domain.key)}?project_id=${ss.projectId}`, { method: "DELETE" });
          const nextDomains = new Set(openDomains.value);
          nextDomains.delete(domain.key);
          openDomains.value = nextDomains;
          notify?.({ kind: "success", text: t("dgov.canvas.domainDeleted", { name: domain.name }) });
          await loadData();
        },
      };
    }

    function askDeleteClass(cls) {
      if (saving.value || !ontologyId.value || !cls) return;
      confirmBox.value = {
        title: t("dgov.canvas.deleteObjectTitle"),
        message: t("dgov.canvas.confirmDeleteClass", { name: cls.alias || cls.className, count: cls.attributes.length }),
        confirmText: t("dgov.canvas.deleteObjectTitle"),
        danger: true,
        run: async () => {
          await dgRequest(`/v1/ontology/${ontologyId.value}/classes/${encodeURIComponent(cls.className)}?project_id=${ss.projectId}`, { method: "DELETE" });
          if (selectedClassName.value === cls.className) selectedClassName.value = "";
          if (focusedAttrKey.value.split("::")[0] === cls.className) focusedAttrKey.value = "";
          notify?.({ kind: "success", text: t("dgov.canvas.classDeleted", { name: cls.alias || cls.className }) });
          await loadData();
        },
      };
    }

    function askDeleteAttribute(cls, attribute) {
      if (saving.value || !ontologyId.value || !cls || !attribute) return;
      if (attribute.system) {
        notify?.({ kind: "info", text: t("dgov.canvas.systemAttrLocked") });
        return;
      }
      confirmBox.value = {
        title: t("dgov.canvas.deleteAttrTitle"),
        message: t("dgov.canvas.confirmDeleteAttr", { name: attribute.alias || attribute.name }),
        confirmText: t("dgov.canvas.deleteAttrTitle"),
        danger: true,
        run: async () => {
          await dgRequest(`/v1/ontology/${ontologyId.value}/classes/${encodeURIComponent(cls.className)}/attributes/${encodeURIComponent(attribute.name)}?project_id=${ss.projectId}`, { method: "DELETE" });
          if (focusedAttrKey.value === attribute.key) focusedAttrKey.value = "";
          notify?.({ kind: "success", text: t("dgov.canvas.attrDeleted", { name: attribute.alias || attribute.name }) });
          await loadData();
        },
      };
    }

    async function readRemapDraft() {
      if (saving.value || loading.value || !ontologyId.value) return;
      saving.value = true;
      try {
        await ensureSession();
        const payload = await dgRequest(`/v1/ontology/${ontologyId.value}/modeling-drafts/read?project_id=${ss.projectId}`, {
          method: "POST",
          body: JSON.stringify({ project_id: ss.projectId, ontology_id: ontologyId.value, draft_key: "remapping" }),
        });
        const draft = payload?.draft || null;
        const remapping = draft?.payload?.remapping;
        const status = String(draft?.status || "").toLowerCase();
        if (!payload?.draft_exists || !remapping || status === "applied" || status === "discarded") {
          notify?.({ kind: "info", text: t("dgov.canvas.noRemapDraft") });
          return;
        }
        remapDraft.value = { revision: draft.revision || 0, ...remapping };
        dialog.value = "remap";
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.remapReadFailed", { error: err?.message || String(err) }) });
      } finally {
        saving.value = false;
      }
    }

    function loadDoneTables(projectId) {
      try {
        const raw = window.localStorage.getItem(`manual-canvas:done:${projectId}`);
        const list = raw ? JSON.parse(raw) : [];
        doneTables.value = new Set(Array.isArray(list) ? list.map(String) : []);
      } catch {
        doneTables.value = new Set();
      }
    }

    function persistDoneTables(projectId) {
      try {
        window.localStorage.setItem(`manual-canvas:done:${projectId}`, JSON.stringify([...doneTables.value]));
      } catch {
        // storage may be unavailable in a host frame; progress stays in memory
      }
    }

    function markTableDone() {
      const table = lineageTable.value || tables.value.find((item) => item.key === selectedTableKey.value);
      if (!table) return;
      const next = new Set(doneTables.value);
      next.add(table.key);
      doneTables.value = next;
      persistDoneTables(ss.projectId);
      const unmapped = (table.fields || []).filter((field) => field.state === "unmapped" && !isSystemSourceField(field)).length;
      if (unmapped) {
        notify?.({ kind: "info", text: t("dgov.canvas.tableDoneWithUnmapped", { table: table.tableName, count: unmapped }) });
      } else {
        notify?.({ kind: "success", text: t("dgov.canvas.tableDone", { table: table.tableName }) });
      }
      const list = tables.value;
      const index = list.findIndex((item) => item.key === table.key);
      if (index >= 0) {
        const after = list.slice(index + 1).concat(list.slice(0, index));
        const nextTable = after.find((item) => !doneTables.value.has(item.key));
        if (nextTable && nextTable.key !== selectedTableKey.value) selectTable(nextTable.key);
      }
    }

    function toggleUnresolved() {
      if (!unresolvedCount.value && !onlyUnresolved.value) {
        notify?.({ kind: "info", text: t("dgov.canvas.noPending") });
        return;
      }
      if (!onlyUnresolved.value && lineageTable.value && !lineageTable.value.fields.some((field) => field.pending)) {
        const target = tables.value.find((table) => table.fields.some((field) => field.pending));
        if (target) selectedTableKey.value = target.key;
      }
      onlyUnresolved.value = !onlyUnresolved.value;
    }

    const datasetSource = computed(() => tables.value.find((table) => table.key === datasetForm.value.tableKey) || null);
    const datasetFields = computed(() => datasetSource.value?.fields || []);
    const datasetMemberColumns = computed(() => (datasetForm.value.members || []).map((item) => String(item.name || "").trim()).filter(Boolean));
    const datasetKeyOptions = computed(() => {
      const keys = [...datasetForm.value.columns, ...datasetMemberColumns.value];
      if (datasetForm.value.kind === "expand" && datasetForm.value.memberKey) keys.push(String(datasetForm.value.memberKey).trim());
      return Array.from(new Set(keys.filter(Boolean)));
    });
    const datasetValid = computed(() => {
      const data = datasetForm.value;
      const source = datasetSource.value;
      if (!source || !String(data.name || "").trim()) return false;
      if (!data.sourceKeys.length || !data.columns.length || !data.keys.length) return false;
      if (data.kind === "expand" && (!data.arrayField || !String(data.memberKey || "").trim())) return false;
      return data.keys.every((key) => datasetKeyOptions.value.includes(key));
    });

    function resetDatasetForm() {
      const table = lineageTable.value || tables.value[0];
      if (!table) return;
      datasetError.value = "";
      datasetResult.value = null;
      datasetForm.value = {
        tableKey: table.key,
        name: `${table.alias || table.tableName}_instance_dataset`,
        kind: "project",
        sourceKeys: [],
        columns: table.fields.slice(0, Math.min(5, table.fields.length)).map((field) => field.name),
        keys: [],
        arrayField: "",
        memberField: "",
        memberKey: "member_id",
        countField: "",
        skipEmpty: false,
        members: [],
      };
    }

    function openInstanceDataset() {
      if (!tables.value.length) return;
      resetDatasetForm();
      datasetOpen.value = true;
    }

    function closeInstanceDataset() {
      if (datasetBusy.value) return;
      datasetOpen.value = false;
    }

    function changeDatasetTable() {
      const table = datasetSource.value;
      datasetForm.value.sourceKeys = [];
      datasetForm.value.keys = [];
      datasetForm.value.columns = table ? table.fields.slice(0, Math.min(5, table.fields.length)).map((field) => field.name) : [];
      datasetForm.value.arrayField = "";
      datasetForm.value.members = [];
      datasetResult.value = null;
      datasetError.value = "";
    }

    function toggleList(field, value) {
      const list = datasetForm.value[field] || [];
      datasetForm.value[field] = list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
    }

    function toggleDatasetColumn(name) {
      toggleList("columns", name);
    }

    function addDatasetMember() {
      datasetForm.value.members = [...datasetForm.value.members, { field: "", name: "" }];
    }

    function removeDatasetMember(index) {
      datasetForm.value.members = datasetForm.value.members.filter((_, idx) => idx !== index);
      datasetForm.value.keys = datasetForm.value.keys.filter((key) => datasetKeyOptions.value.includes(key));
    }

    async function runInstanceDataset(preview) {
      if (datasetBusy.value) return;
      const data = datasetForm.value;
      const source = datasetSource.value;
      if (!source || !String(data.name || "").trim() || !data.sourceKeys.length || !data.columns.length || !data.keys.length) {
        datasetError.value = t("dgov.canvas.instanceFormInvalid");
        return;
      }
      if (data.kind === "expand" && (!data.arrayField || !String(data.memberKey || "").trim())) {
        datasetError.value = t("dgov.canvas.instanceFormInvalid");
        return;
      }
      if (!preview && !datasetResult.value) return;
      const plan = {
        kind: data.kind,
        table_name: source.tableName,
        source_key_fields: [...data.sourceKeys],
        columns: Object.fromEntries(data.columns.map((field) => [field, field])),
      };
      if (data.kind === "expand") {
        Object.assign(plan, {
          array_field: data.arrayField,
          member_key: String(data.memberKey || "").trim(),
          member_field: String(data.memberField || "").trim(),
          empty_array: data.skipEmpty ? "skip" : "error",
        });
        const members = (data.members || []).filter((item) => String(item.field || "").trim() || String(item.name || "").trim());
        if (members.some((item) => !String(item.field || "").trim() || !String(item.name || "").trim())) {
          datasetError.value = t("dgov.canvas.instanceFormInvalid");
          return;
        }
        if (members.length) {
          plan.member_columns = Object.fromEntries(members.map((item) => [String(item.name).trim(), String(item.field).trim()]));
        }
      } else if (data.kind === "group" && String(data.countField || "").trim()) {
        plan.count_field = String(data.countField).trim();
      }
      datasetBusy.value = preview ? "preview" : "save";
      datasetError.value = "";
      try {
        await ensureSession();
        const body = {
          name: String(data.name).trim(),
          source_datasource_id: Number(source.sourceId),
          key_fields: [...data.keys],
          instance_derivation: plan,
          preview,
        };
        if (!preview && datasetResult.value?.result_fingerprint) body.expected_result = datasetResult.value.result_fingerprint;
        const response = await dgRequest(`/v1/data-access/sql-datasets?project_id=${ss.projectId}`, {
          method: "POST",
          body: JSON.stringify(body),
        });
        if (preview) {
          datasetResult.value = response || {};
        } else {
          notify?.({ kind: "success", text: t("dgov.canvas.instanceCreated", { name: String(data.name).trim() }) });
          datasetOpen.value = false;
          datasetResult.value = null;
          await loadData();
        }
      } catch (err) {
        datasetError.value = t("dgov.canvas.instanceFailed", { error: err?.message || String(err) });
      } finally {
        datasetBusy.value = "";
      }
    }

    watch(
      () => datasetForm.value,
      () => {
        datasetResult.value = null;
      },
      { deep: true },
    );

    watch(datasetKeyOptions, (options) => {
      const allowed = new Set(options);
      datasetForm.value.keys = datasetForm.value.keys.filter((key) => allowed.has(key));
    });

    const dialogTitle = computed(() => {
      const editingKind = editing.value.kind;
      if (dialog.value === "domain") return editingKind === "domain" ? t("dgov.canvas.editDomainTitle") : t("dgov.canvas.newDomainTitle");
      if (dialog.value === "class") return editingKind === "class" ? t("dgov.canvas.editObjectTitle") : t("dgov.canvas.newObjectTitle");
      if (dialog.value === "attribute") return editingKind === "attribute" ? t("dgov.canvas.editAttributeTitle") : t("dgov.canvas.newAttributeTitle");
      if (dialog.value === "remap") return t("dgov.canvas.remapTitle");
      return "";
    });

    function closeDialog() {
      if (dialogSaving.value) return;
      dialog.value = null;
      formError.value = "";
    }

    async function submitDialog() {
      if (dialogSaving.value || saving.value) return;
      const kind = dialog.value;
      const data = form.value || {};
      if (!ontologyId.value) {
        formError.value = t("dgov.canvas.noOntology");
        return;
      }
      const trimmed = (value) => String(value ?? "").trim();
      const identifier = (value) => /^[A-Za-z][A-Za-z0-9_]*$/.test(trimmed(value));
      if (kind === "domain") {
        if (!trimmed(data.name) || !trimmed(data.domain_key)) {
          formError.value = t("dgov.canvas.formRequired");
          return;
        }
        if (!identifier(data.domain_key)) {
          formError.value = t("dgov.canvas.formBadKey");
          return;
        }
      } else if (kind === "class") {
        if (!trimmed(data.class_name) || !trimmed(data.class_alias)) {
          formError.value = t("dgov.canvas.formRequired");
          return;
        }
        if (!identifier(data.class_name)) {
          formError.value = t("dgov.canvas.formBadKey");
          return;
        }
      } else if (kind === "attribute") {
        if (!trimmed(data.className) || !trimmed(data.name) || !trimmed(data.alias)) {
          formError.value = t("dgov.canvas.formRequired");
          return;
        }
        if (!identifier(data.name)) {
          formError.value = t("dgov.canvas.formBadKey");
          return;
        }
      }
      dialogSaving.value = true;
      formError.value = "";
      saving.value = true;
      const editKey = editing.value.key || "";
      try {
        await ensureSession();
        const pid = ss.projectId;
        const oid = ontologyId.value;
        if (editing.value.kind === "domain" && editKey) {
          await dgRequest(`/v1/ontology/${oid}/domains/${encodeURIComponent(editKey)}?project_id=${pid}`, {
            method: "PUT",
            body: JSON.stringify({
              name: trimmed(data.name),
              parent_domain_id: data.parent_domain_id ?? null,
              color: trimmed(data.color) || "#6366f1",
              description: trimmed(data.description) || null,
            }),
          });
          notify?.({ kind: "success", text: t("dgov.canvas.domainUpdated") });
          dialog.value = null;
          editing.value = { kind: "", key: "" };
          await loadData();
          return;
        }
        if (editing.value.kind === "class" && editKey) {
          const raw = rawClassOf(editKey) || {};
          await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(editKey)}?project_id=${pid}`, {
            method: "PUT",
            body: JSON.stringify({
              class_alias: trimmed(data.class_alias),
              domain: trimmed(data.domain) || null,
              description: trimmed(data.description),
              source_refs: Array.isArray(raw.source_refs) ? raw.source_refs : [],
              identity_rule: raw.identity_rule || null,
            }),
          });
          notify?.({ kind: "success", text: t("dgov.canvas.classUpdated") });
          dialog.value = null;
          editing.value = { kind: "", key: "" };
          await loadData();
          const cls = classByName.value.get(editKey);
          if (cls) {
            selectedClassName.value = cls.className;
            selectedTableKey.value = "";
            focusedFieldKey.value = "";
            const nextDomains = new Set(openDomains.value);
            nextDomains.add(cls.domainKey);
            openDomains.value = nextDomains;
            const nextObjects = new Set(openObjects.value);
            nextObjects.add(cls.className);
            openObjects.value = nextObjects;
          }
          return;
        }
        if (editing.value.kind === "attribute" && editKey) {
          const [editClassName, originalName] = editKey.split("::");
          const rawCls = rawClassOf(editClassName) || {};
          const rawAttr = (rawCls.attributes || []).find((item) => (item.name || item.attr_key) === originalName) || {};
          const constraint = rawAttr.constraint_spec && typeof rawAttr.constraint_spec === "object"
            ? JSON.parse(JSON.stringify(rawAttr.constraint_spec))
            : {};
          const nullable = data.nullable !== false;
          if (constraint.null_policy && typeof constraint.null_policy === "object") constraint.null_policy.allowed = nullable;
          else constraint.null_policy = { allowed: nullable };
          await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(editClassName)}/attributes/${encodeURIComponent(originalName)}?project_id=${pid}`, {
            method: "PUT",
            body: JSON.stringify({
              name: originalName,
              alias: trimmed(data.alias),
              type: trimmed(data.type) || "string",
              is_pk: Boolean(rawAttr.is_primary_key),
              nullable,
              constraint_spec: constraint,
              generation_spec: rawAttr.generation_spec || {},
              description: trimmed(data.description),
              enabled: rawAttr.enabled !== false && rawAttr.enable !== false,
            }),
          });
          notify?.({ kind: "success", text: t("dgov.canvas.attrUpdated") });
          dialog.value = null;
          editing.value = { kind: "", key: "" };
          await loadData();
          const cls = classByName.value.get(editClassName);
          if (cls) {
            selectedClassName.value = editClassName;
            selectedTableKey.value = "";
            focusedFieldKey.value = "";
            focusedAttrKey.value = `${editClassName}::${originalName}`;
            const nextDomains = new Set(openDomains.value);
            nextDomains.add(cls.domainKey);
            openDomains.value = nextDomains;
            const nextObjects = new Set(openObjects.value);
            nextObjects.add(editClassName);
            openObjects.value = nextObjects;
          }
          return;
        }
        if (kind === "domain") {
          const payload = await dgRequest(`/v1/ontology/${oid}/domains?project_id=${pid}`, {
            method: "POST",
            body: JSON.stringify({
              name: trimmed(data.name),
              domain_key: trimmed(data.domain_key).toLowerCase(),
              color: trimmed(data.color) || "#6366f1",
              description: trimmed(data.description) || null,
            }),
          });
          const createdKey = String(payload?.domain_key || trimmed(data.domain_key).toLowerCase());
          notify?.({ kind: "success", text: t("dgov.canvas.domainCreated", { name: trimmed(data.name) }) });
          dialog.value = null;
          const next = new Set(openDomains.value);
          next.add(createdKey);
          openDomains.value = next;
          await loadData();
        } else if (kind === "class") {
          const payload = await dgRequest(`/v1/ontology/${oid}/classes?project_id=${pid}`, {
            method: "POST",
            body: JSON.stringify({
              ontology_id: oid,
              class_name: trimmed(data.class_name),
              class_alias: trimmed(data.class_alias),
              entity_type: "business_entity",
              domain: trimmed(data.domain) || null,
              description: trimmed(data.description) || null,
              source_type: "manual",
            }),
          });
          const createdName = String(payload?.class_name || trimmed(data.class_name).toLowerCase());
          notify?.({ kind: "success", text: t("dgov.canvas.classCreated", { name: trimmed(data.class_alias) }) });
          dialog.value = null;
          await loadData();
          const created = classByName.value.get(createdName);
          if (created) {
            selectedClassName.value = createdName;
            selectedTableKey.value = "";
            focusedFieldKey.value = "";
            focusedAttrKey.value = "";
            const nextDomains = new Set(openDomains.value);
            nextDomains.add(created.domainKey);
            openDomains.value = nextDomains;
            const nextObjects = new Set(openObjects.value);
            nextObjects.add(createdName);
            openObjects.value = nextObjects;
          }
        } else if (kind === "attribute") {
          const className = trimmed(data.className);
          const detail = await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(className)}?project_id=${pid}`);
          const classId = Number(detail?.id ?? detail?.data?.id ?? 0);
          if (!classId) throw new Error(t("dgov.canvas.classMissing", { className }));
          const payload = await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(className)}/attributes?project_id=${pid}`, {
            method: "POST",
            body: JSON.stringify({
              class_id: classId,
              name: trimmed(data.name),
              alias: trimmed(data.alias),
              type: trimmed(data.type) || "string",
              description: trimmed(data.description) || null,
              nullable: data.nullable !== false,
            }),
          });
          const createdName = String(payload?.name || payload?.attr_key || trimmed(data.name));
          notify?.({ kind: "success", text: t("dgov.canvas.attrCreated", { name: trimmed(data.alias) }) });
          dialog.value = null;
          focusedAttrKey.value = "";
          await loadData();
          const cls = classByName.value.get(className);
          if (cls) {
            selectedClassName.value = className;
            selectedTableKey.value = "";
            focusedFieldKey.value = "";
            focusedAttrKey.value = `${className}::${createdName}`;
            const nextDomains = new Set(openDomains.value);
            nextDomains.add(cls.domainKey);
            openDomains.value = nextDomains;
            const nextObjects = new Set(openObjects.value);
            nextObjects.add(className);
            openObjects.value = nextObjects;
          }
        }
      } catch (err) {
        formError.value = editKey
          ? t("dgov.canvas.saveFailed", { error: err?.message || String(err) })
          : t("dgov.canvas.createFailed", { error: err?.message || String(err) });
      } finally {
        dialogSaving.value = false;
        saving.value = false;
      }
    }

    function notReady() {
      notify?.({ kind: "info", text: t("dgov.canvas.notReady") });
    }

    function goBack() {
      if (!canLeaveMapping()) return;
      const event = new CustomEvent("dgov:close-modeling-canvas");
      try {
        window.dispatchEvent(event);
      } catch {
        // ignore
      }
      try {
        if (window.parent && window.parent !== window) window.parent.dispatchEvent(new CustomEvent("dgov:close-modeling-canvas"));
      } catch {
        // cross-frame host may refuse events; the workbench overlay button remains available.
      }
    }

    function fitCanvas() {
      scale.value = 1;
      camYaw.value = PROJ_CAM.yaw;
      camPitch.value = PROJ_CAM.pitch;
      pan.value = { x: 0, y: 0 };
    }

    function zoomBy(factor) {
      const next = Math.min(8, Math.max(0.32, scale.value * factor));
      scale.value = Number(next.toFixed(3));
    }
    function stepTable(direction) {
      const list = tables.value;
      if (!list.length) return;
      const currentKey = lineageTable.value?.key || "";
      const index = Math.max(0, list.findIndex((table) => table.key === currentKey));
      const nextIndex = (index + direction + list.length) % list.length;
      selectedTableKey.value = list[nextIndex].key;
      selectedClassName.value = "";
      focusedFieldKey.value = "";
    }

    function onWheel(event) {
      const rect = event.currentTarget.getBoundingClientRect();
      const before = scale.value;
      zoomBy(event.deltaY < 0 ? 1.1 : 0.9);
      const ratio = scale.value / before;
      const x = event.clientX - rect.left - rect.width / 2;
      const y = event.clientY - rect.top - rect.height * 0.45;
      pan.value = { x: x - (x - pan.value.x) * ratio, y: y - (y - pan.value.y) * ratio };
    }

    function normalizeCanvasName(value) {
      return String(value ?? "").trim().toLowerCase();
    }

    function isSystemSourceField(field) {
      const name = normalizeCanvasName(field?.name);
      return !name || name.startsWith("__datagov_") || name.startsWith("_datagov_") || name === "__datagov_row_key";
    }

    function canvasTypeFamily(type) {
      const value = normalizeCanvasName(type);
      if (!value) return "text";
      if (/^(char|varchar|nvarchar|text|string|clob|uuid)/.test(value)) return "text";
      if (/^(bigint|int8|long)$/.test(value)) return "bigint";
      if (/^(int|integer|int4|smallint|tinyint|mediumint)/.test(value)) return "int";
      if (/^(decimal|numeric|number|float|double|real)/.test(value)) return "number";
      if (/^(bool|boolean)/.test(value)) return "boolean";
      if (/^date$/.test(value)) return "date";
      if (/^(datetime|timestamp)/.test(value)) return "datetime";
      if (/^(json|jsonb|object|array)/.test(value)) return "json";
      return value;
    }

    function canvasAttrTypeOf(fieldType) {
      const value = normalizeCanvasName(fieldType);
      if (/^(bigint|int8|long)$/.test(value)) return "bigint";
      if (/^(int|integer|int4|smallint|tinyint|mediumint)/.test(value)) return "int";
      if (/^(decimal|numeric|number)$/.test(value)) return "decimal";
      if (/^(float|double|real|float4|float8)/.test(value)) return "float";
      if (/^(bool|boolean)/.test(value)) return "boolean";
      if (value === "date") return "date";
      if (/^(datetime|timestamp)/.test(value)) return "datetime";
      if (/^(json|jsonb|object|array)/.test(value)) return "json";
      return "string";
    }

    function canvasTypesCompatible(fieldType, attrType) {
      const source = canvasTypeFamily(fieldType);
      const target = canvasTypeFamily(attrType);
      if (source === target) return true;
      if (source === "int" && target === "bigint") return true;
      if (source === "number" && (target === "int" || target === "bigint" || target === "number")) return true;
      if (source === "text" && target === "json") return true;
      if ((source === "date" || source === "datetime") && (target === "date" || target === "datetime")) return true;
      return false;
    }

    function canvasUniqueAttrName(fieldName, usedNames) {
      let base = String(fieldName || "").trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
      if (!base) base = `attr_${Date.now().toString(36).slice(-4)}`;
      if (/^\d/.test(base)) base = `a_${base}`;
      let name = base;
      let index = 2;
      while (usedNames.has(name.toLowerCase())) {
        name = `${base}_${index}`;
        index += 1;
      }
      usedNames.add(name.toLowerCase());
      return name;
    }

    function canvasMatchAttribute(cls, field) {
      const attributes = (cls?.attributes || []).filter((attribute) => !attribute.system);
      const candidates = [field?.name, field?.alias].map((value) => normalizeCanvasName(value)).filter(Boolean);
      for (const candidate of candidates) {
        const byName = attributes.find((attribute) => normalizeCanvasName(attribute.name) === candidate);
        if (byName) return byName;
        const byAlias = attributes.find((attribute) => normalizeCanvasName(attribute.alias) === candidate);
        if (byAlias) return byAlias;
      }
      return null;
    }

    function canvasNewAttributeSpec(field, cls) {
      const usedNames = new Set((cls.attributes || []).map((attribute) => normalizeCanvasName(attribute.name)));
      const usedAliases = new Set((cls.attributes || []).map((attribute) => normalizeCanvasName(attribute.alias || attribute.name)));
      const name = canvasUniqueAttrName(field.name, usedNames);
      const baseAlias = String(field.alias || field.name || "属性").trim() || "属性";
      let alias = baseAlias;
      let index = 2;
      while (usedAliases.has(alias.toLowerCase())) {
        alias = `${baseAlias} ${index}`;
        index += 1;
      }
      return { name, alias, type: canvasAttrTypeOf(field.type) };
    }

    function planWholeTableMap(table, cls) {
      const used = new Set((cls.attributes || []).map((attribute) => normalizeCanvasName(attribute.name)));
      const items = [];
      let skipped = 0;
      for (const field of table?.fields || []) {
        if (isSystemSourceField(field)) {
          skipped += 1;
          continue;
        }
        if ((field.mappings || []).length) {
          skipped += 1;
          continue;
        }
        const existing = canvasMatchAttribute(cls, field);
        if (existing) {
          const kind = canvasTypesCompatible(field.type, existing.type) ? "direct" : "type_cast";
          items.push({ field, isNew: false, attr: { name: existing.name, alias: existing.alias || existing.name, type: existing.type }, kind });
        } else {
          const name = canvasUniqueAttrName(field.name, used);
          items.push({
            field,
            isNew: true,
            attr: { name, alias: field.alias || field.name, type: canvasAttrTypeOf(field.type) },
            kind: "direct",
          });
        }
      }
      const matched = items.filter((item) => !item.isNew).length;
      const created = items.filter((item) => item.isNew).length;
      const converted = items.filter((item) => item.kind === "type_cast").length;
      return { items, skipped, matched, created, converted };
    }

    async function createAttrsForItems(cls, items) {
      const newItems = items.filter((item) => item.isNew);
      if (!newItems.length) return;
      await ensureSession();
      const pid = ss.projectId;
      const oid = ontologyId.value;
      const detail = await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(cls.className)}?project_id=${pid}`);
      const classId = Number(detail?.id ?? detail?.data?.id ?? 0);
      if (!classId) throw new Error(t("dgov.canvas.classMissing", { className: cls.className }));
      for (const item of newItems) {
        const payload = await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(cls.className)}/attributes?project_id=${pid}`, {
          method: "POST",
          body: JSON.stringify({
            class_id: classId,
            name: item.attr.name,
            alias: item.attr.alias,
            type: item.attr.type,
            description: null,
            nullable: true,
          }),
        });
        item.attr = {
          name: String(payload?.name || payload?.attr_key || item.attr.name),
          alias: String(payload?.alias || item.attr.alias),
          type: String(payload?.type || item.attr.type),
        };
      }
    }

    async function writeWholeTablePlan(table, cls, plan) {
      await ensureSession();
      await createAttrsForItems(cls, plan.items);
      const definitionsToPut = plan.items.map((item) => buildDefinition(table, item.field, cls, item.attr, item.kind));
      if (!definitionsToPut.length) return;
      await putDefinitions(definitionsToPut);
    }

    function selectMappedPair(table, cls, fieldKey = "", attrKey = "") {
      selectedTableKey.value = table?.key || "";
      selectedClassName.value = cls?.className || "";
      focusedFieldKey.value = fieldKey;
      focusedAttrKey.value = attrKey;
      selectedWireKey.value = "";
      pendingDelete.value = "";
      if (cls) {
        const nextDomains = new Set(openDomains.value);
        nextDomains.add(cls.domainKey);
        openDomains.value = nextDomains;
        const nextObjects = new Set(openObjects.value);
        nextObjects.add(cls.className);
        openObjects.value = nextObjects;
      }
    }

    async function applyWholeTablePlan(table, cls, plan, options = {}) {
      if (!plan.items.length) {
        notify?.({ kind: "info", text: t("dgov.canvas.noMapFields") });
        return;
      }
      const run = async () => {
        if (saving.value) return;
        saving.value = true;
        try {
          await writeWholeTablePlan(table, cls, plan);
          notify?.({
            kind: "success",
            text: t("dgov.canvas.wholeMapped", {
              mapped: plan.items.length,
              matched: plan.matched,
              created: plan.created,
              converted: plan.converted,
              skipped: plan.skipped,
            }),
          });
          selectMappedPair(table, cls);
          await loadData();
        } catch (err) {
          notify?.({ kind: "error", text: t("dgov.canvas.wholeMapFailed", { error: err?.message || String(err) }) });
        } finally {
          saving.value = false;
        }
      };
      if (plan.created && !options.skipConfirm) {
        confirmBox.value = {
          title: t("dgov.canvas.wholeMapTitle", { name: cls.alias || cls.className }),
          message: t("dgov.canvas.wholeMapConfirm", {
            name: cls.alias || cls.className,
            total: plan.items.length,
            matched: plan.matched,
            created: plan.created,
            converted: plan.converted,
            skipped: plan.skipped,
          }),
          confirmText: t("dgov.canvas.continueMap"),
          danger: false,
          run,
        };
        return;
      }
      await run();
    }

    async function mapWholeTableToClass(table, cls) {
      if (!table || !cls) return;
      const plan = planWholeTableMap(table, cls);
      await applyWholeTablePlan(table, cls, plan);
    }

    function objectIdentityFromTable(table) {
      let base = String(table?.tableName || "").trim().replace(/[^A-Za-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
      if (!base) base = "object";
      if (/^\d/.test(base)) base = `c_${base}`;
      const usedNames = new Set(classes.value.map((cls) => cls.className.toLowerCase()));
      const usedAliases = new Set(classes.value.map((cls) => String(cls.alias || cls.className).trim().toLowerCase()));
      const baseAlias = String(table?.alias || table?.tableName || base).trim() || base;
      let name = base;
      let alias = baseAlias;
      let index = 2;
      while (usedNames.has(name.toLowerCase()) || usedAliases.has(alias.toLowerCase())) {
        name = `${base}_${index}`;
        alias = `${baseAlias} ${index}`;
        index += 1;
      }
      return { className: name, alias };
    }

    function createObjectFromTableInDomain(table, domainKey) {
      if (!table || !domainKey || saving.value) return;
      const domain = domainMap.value.get(domainKey) || domainMap.value.get("__ungrouped__");
      const domainLabel = domain?.name || domainKey;
      const identity = objectIdentityFromTable(table);
      const className = identity.className;
      const alias = identity.alias;
      const mapableCount = (table.fields || []).filter((field) => !isSystemSourceField(field)).length;
      confirmBox.value = {
        title: t("dgov.canvas.createAndMapTitle", { name: alias }),
        message: t("dgov.canvas.createAndMapConfirm", {
          table: table.tableName,
          domain: domainLabel,
          name: alias,
          count: mapableCount,
        }),
        confirmText: t("dgov.canvas.newObject"),
        danger: false,
        run: async () => {
          if (saving.value) return;
          saving.value = true;
          try {
            await ensureSession();
            const pid = ss.projectId;
            const oid = ontologyId.value;
            const payload = await dgRequest(`/v1/ontology/${oid}/classes?project_id=${pid}`, {
              method: "POST",
              body: JSON.stringify({
                ontology_id: oid,
                class_name: className,
                class_alias: alias,
                entity_type: "business_entity",
                domain: domainKey,
                description: `从源表 ${table.tableName} 新建的本体对象`,
                source_table: table.tableName,
                source_tables: [table.tableName],
                source_type: "manual",
              }),
            });
            const createdName = String(payload?.class_name || className);
            await loadData();
            const cls = classByName.value.get(createdName);
            if (!cls) throw new Error(t("dgov.canvas.classMissing", { className: createdName }));
            const plan = planWholeTableMap(table, cls);
            if (plan.items.length) {
              await writeWholeTablePlan(table, cls, plan);
              notify?.({
                kind: "success",
                text: t("dgov.canvas.createAndMapDone", {
                  name: alias,
                  mapped: plan.items.length,
                  created: plan.created,
                }),
              });
            } else {
              notify?.({ kind: "success", text: t("dgov.canvas.classCreated", { name: alias }) });
            }
            selectMappedPair(table, cls);
            await loadData();
          } catch (err) {
            notify?.({ kind: "error", text: t("dgov.canvas.wholeMapFailed", { error: err?.message || String(err) }) });
          } finally {
            saving.value = false;
          }
        },
      };
    }

    async function moveObjectToDomain(className, domainKey) {
      if (!className || !domainKey || saving.value || !ontologyId.value) return;
      const cls = classByName.value.get(className);
      if (!cls) return;
      if (cls.domainKey === domainKey) {
        notify?.({ kind: "info", text: t("dgov.canvas.sameDomain") });
        return;
      }
      const raw = rawClassOf(className) || {};
      const domain = domainMap.value.get(domainKey) || domainMap.value.get("__ungrouped__");
      saving.value = true;
      try {
        await ensureSession();
        await dgRequest(`/v1/ontology/${ontologyId.value}/classes/${encodeURIComponent(className)}?project_id=${ss.projectId}`, {
          method: "PUT",
          body: JSON.stringify({
            class_alias: raw.class_alias || cls.alias || className,
            domain: domainKey,
            description: raw.description || "",
            source_refs: Array.isArray(raw.source_refs) ? raw.source_refs : [],
            identity_rule: raw.identity_rule || null,
          }),
        });
        notify?.({
          kind: "success",
          text: t("dgov.canvas.objectMovedDomain", { name: cls.alias || className, domain: domain?.name || domainKey }),
        });
        const nextDomains = new Set(openDomains.value);
        nextDomains.add(domainKey);
        openDomains.value = nextDomains;
        const nextObjects = new Set(openObjects.value);
        nextObjects.add(className);
        openObjects.value = nextObjects;
        selectedClassName.value = className;
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.objectMoveFailed", { error: err?.message || String(err) }) });
      } finally {
        saving.value = false;
      }
    }

    async function createAttributeAndMapping(table, field, cls, specOverride = null) {
      if (!table || !field || !cls || saving.value) return;
      if (isSystemSourceField(field)) {
        notify?.({ kind: "info", text: t("dgov.canvas.systemFieldSkipped") });
        return;
      }
      const spec = specOverride && typeof specOverride === "object" ? specOverride : canvasNewAttributeSpec(field, cls);
      saving.value = true;
      try {
        await ensureSession();
        const pid = ss.projectId;
        const oid = ontologyId.value;
        const detail = await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(cls.className)}?project_id=${pid}`);
        const classId = Number(detail?.id ?? detail?.data?.id ?? 0);
        if (!classId) throw new Error(t("dgov.canvas.classMissing", { className: cls.className }));
        const payload = await dgRequest(`/v1/ontology/${oid}/classes/${encodeURIComponent(cls.className)}/attributes?project_id=${pid}`, {
          method: "POST",
          body: JSON.stringify({
            class_id: classId,
            name: spec.name,
            alias: spec.alias,
            type: spec.type,
            description: null,
            nullable: true,
          }),
        });
        const created = {
          name: String(payload?.name || payload?.attr_key || spec.name),
          alias: String(payload?.alias || spec.alias),
        };
        await putDefinitions([buildDefinition(table, field, cls, created, "direct")]);
        notify?.({
          kind: "success",
          text: t("dgov.canvas.fieldNewAttrMapped", {
            object: cls.alias || cls.className,
            attr: created.alias || created.name,
            field: field.name,
          }),
        });
        selectMappedPair(table, cls, field.key, `${cls.className}::${created.name}`);
        await loadData();
      } catch (err) {
        notify?.({ kind: "error", text: t("dgov.canvas.fieldMapFailed", { error: err?.message || String(err) }) });
      } finally {
        saving.value = false;
      }
    }

    async function mapFieldToObject(table, field, cls) {
      if (!table || !field || !cls || saving.value) return;
      if (isSystemSourceField(field)) {
        notify?.({ kind: "info", text: t("dgov.canvas.systemFieldSkipped") });
        return;
      }
      if ((field.mappings || []).some((mapping) => mapping.className === cls.className)) {
        notify?.({ kind: "info", text: t("dgov.canvas.mappingExists") });
        return;
      }
      const match = canvasMatchAttribute(cls, field);
      if (match) {
        const attribute = (cls.attributes || []).find((item) => item.name === match.name);
        if (attribute) {
          await createMapping(table, field, cls, attribute);
        }
        return;
      }
      await createAttributeAndMapping(table, field, cls);
    }

    function mapFieldToNewAttribute(table, field, cls) {
      if (!table || !field || !cls || saving.value) return;
      if (isSystemSourceField(field)) {
        notify?.({ kind: "info", text: t("dgov.canvas.systemFieldSkipped") });
        return;
      }
      const spec = canvasNewAttributeSpec(field, cls);
      confirmBox.value = {
        title: t("dgov.canvas.newAttrFromFieldTitle"),
        message: t("dgov.canvas.newAttrFromFieldConfirm", {
          object: cls.alias || cls.className,
          field: field.alias || field.name,
          attr: `${spec.alias} / ${spec.name}`,
          type: spec.type,
        }),
        confirmText: t("dgov.canvas.confirmCreate"),
        danger: false,
        run: async () => {
          await createAttributeAndMapping(table, field, cls, spec);
        },
      };
    }

    function projectionDropTarget(x, y) {
      const el = document.elementFromPoint(x, y);
      if (!el || !el.closest) return { kind: "", key: "" };
      const objectEl = el.closest("[data-proj-object]");
      if (objectEl) return { kind: "object", key: objectEl.getAttribute("data-proj-object") || "" };
      const tableEl = el.closest("[data-proj-table]");
      if (tableEl) return { kind: "table", key: tableEl.getAttribute("data-proj-table") || "" };
      const domainEl = el.closest("[data-proj-domain]");
      if (domainEl) return { kind: "domain", key: domainEl.getAttribute("data-proj-domain") || "" };
      return { kind: "", key: "" };
    }

    function canDropOnProjection(drag, target) {
      if (!drag || !target || !target.kind || !target.key) return false;
      if (target.kind === "domain" && target.key === "__ungrouped__") return false;
      if (drag.type === "field") return target.kind === "object";
      if (drag.type === "table") return target.kind === "object" || target.kind === "domain";
      if (drag.type === "object") {
        if (target.kind === "table") return target.key !== drag.key;
        if (target.kind === "domain") return target.key !== (classByName.value.get(drag.key)?.domainKey || "");
      }
      return false;
    }

    function beginProjDrag(event, state) {
      if (!event || event.button !== 0 || saving.value) return;
      projDrag.value = {
        ...state,
        startX: event.clientX,
        startY: event.clientY,
        x: event.clientX,
        y: event.clientY,
        moved: false,
      };
      projDrop.value = { kind: "", key: "" };
    }

    function startProjectionNodeDrag(event, type, key) {
      if (viewTab.value !== "projection") return;
      let label = key;
      if (type === "table") {
        const table = tables.value.find((item) => item.key === key);
        label = table?.alias || table?.tableName || key;
      } else {
        const cls = classByName.value.get(key);
        label = cls?.alias || key;
      }
      beginProjDrag(event, { type, key, label });
    }

    function startProjectionFieldDrag(event, table, field) {
      if (event.button !== 0 || viewTab.value !== "projection" || !table || !field) return;
      beginProjDrag(event, {
        type: "field",
        key: `${table.key}::${field.name}`,
        tableKey: table.key,
        fieldKey: field.key,
        label: field.alias || field.name,
      });
    }

    function startProjectionFieldDragByKey(event, tableKey, fieldKey) {
      const table = tables.value.find((item) => item.key === tableKey);
      const field = table?.fields.find((item) => item.key === fieldKey);
      if (table && field) startProjectionFieldDrag(event, table, field);
    }

    function startOrbit(event) {
      if (event.button !== 2) return;
      orbitDrag.value = { x: event.clientX, y: event.clientY, yaw: camYaw.value, pitch: camPitch.value };
    }

    function drillToLineage(type, key) {
      if (!key) return;
      if (type === "table") {
        selectTable(key);
        if (!selectedTableKey.value) selectedTableKey.value = key;
      } else {
        const cls = classByName.value.get(key);
        if (cls) {
          selectedClassName.value = key;
          const sourceTable = tables.value.find((table) => (table.fields || []).some((field) => (field.mappings || []).some((mapping) => mapping.className === key)));
          if (sourceTable) selectedTableKey.value = sourceTable.key;
          const nextDomains = new Set(openDomains.value);
          nextDomains.add(cls.domainKey);
          openDomains.value = nextDomains;
          const nextObjects = new Set(openObjects.value);
          nextObjects.add(key);
          openObjects.value = nextObjects;
        }
      }
      viewTab.value = "lineage";
    }

    async function handleProjectionDrop(drag, drop) {
      if (drag.type === "table" && drop.kind === "object") {
        const table = tables.value.find((item) => item.key === drag.key);
        const cls = classByName.value.get(drop.key);
        if (table && cls) await mapWholeTableToClass(table, cls);
        return;
      }
      if (drag.type === "object" && drop.kind === "table") {
        const table = tables.value.find((item) => item.key === drop.key);
        const cls = classByName.value.get(drag.key);
        if (table && cls) await mapWholeTableToClass(table, cls);
        return;
      }
      if (drag.type === "table" && drop.kind === "domain") {
        const table = tables.value.find((item) => item.key === drag.key);
        if (table) createObjectFromTableInDomain(table, drop.key);
        return;
      }
      if (drag.type === "object" && drop.kind === "domain") {
        await moveObjectToDomain(drag.key, drop.key);
        return;
      }
      if (drag.type === "field" && drop.kind === "object") {
        const table = tables.value.find((item) => item.key === drag.tableKey);
        const field = table?.fields.find((item) => item.key === drag.fieldKey);
        const cls = classByName.value.get(drop.key);
        if (table && field && cls) await mapFieldToObject(table, field, cls);
      }
    }

    function startPan(event) {
      if (event.button === 2) {
        startOrbit(event);
        return;
      }
      if (event.button !== 0) return;
      dragging.value = true;
      dragStart = { x: event.clientX, y: event.clientY, px: pan.value.x, py: pan.value.y };
    }

    function onMouseMove(event) {
      if (orbitDrag.value) {
        const orbit = orbitDrag.value;
        camYaw.value = orbit.yaw + (event.clientX - orbit.x) * 0.0055;
        camPitch.value = Math.min(68 * Math.PI / 180, Math.max(10 * Math.PI / 180, orbit.pitch + (event.clientY - orbit.y) * 0.0035));
        return;
      }
      if (projDrag.value) {
        const drag = projDrag.value;
        const moved = drag.moved || Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) > 5;
        const next = { ...drag, x: event.clientX, y: event.clientY, moved };
        projDrag.value = next;
        if (moved) {
          const target = projectionDropTarget(event.clientX, event.clientY);
          projDrop.value = canDropOnProjection(next, target) ? target : { kind: "", key: "" };
        } else {
          projDrop.value = { kind: "", key: "" };
        }
        return;
      }
      if (!dragging.value || !dragStart) return;
      pan.value = {
        x: dragStart.px + (event.clientX - dragStart.x),
        y: dragStart.py + (event.clientY - dragStart.y),
      };
    }

    function stopPan(event) {
      if (orbitDrag.value) {
        orbitDrag.value = null;
        return;
      }
      const drag = projDrag.value;
      if (drag) {
        const drop = projDrop.value;
        projDrag.value = null;
        projDrop.value = { kind: "", key: "" };
        if (drag.moved && drop.kind) void handleProjectionDrop(drag, drop);
        return;
      }
      dragging.value = false;
      dragStart = null;
    }

    async function loadData() {
      if (loading.value) return;
      loading.value = true;
      loadError.value = "";
      try {
        await ensureSession();
        if (doneStorageLoadedFor !== ss.projectId) {
          doneStorageLoadedFor = ss.projectId;
          loadDoneTables(ss.projectId);
        }
        const pid = ss.projectId;
        const [project, sourcesPayload] = await Promise.all([
          dgRequest(`/v1/projects/${pid}`).catch(() => ({})),
          dgRequest(`/v1/data-access/sources?project_id=${pid}`),
        ]);
        projectName.value = project?.name || project?.project_name || `项目 ${pid}`;
        const sources = Array.isArray(sourcesPayload?.sources) ? sourcesPayload.sources : [];
        const tablesPerSource = await Promise.all(sources.map((source) =>
          dgRequest(`/v1/data-access/sources/${source.id}/tables?project_id=${pid}`)
            .then((payload) => ({ source, tables: Array.isArray(payload?.tables) ? payload.tables : [] }))
            .catch(() => ({ source, tables: [] })),
        ));
        const nameMap = {};
        const typeMap = {};
        const nextTables = [];
        for (const { source, tables: sourceTables } of tablesPerSource) {
          nameMap[source.id] = source.name || `数据源 ${source.id}`;
          typeMap[source.id] = source.type || "";
          const sourceName = source.name || `数据源 ${source.id}`;
          for (const table of sourceTables) {
            const fields = (table.columns || []).map((column) => ({
              key: `${source.id}::${table.table_name}::${column.name}`,
              name: column.name || "",
              alias: column.display_name || column.semantic_name || column.comment || column.name || "",
              type: column.type || column.data_type || "",
              primaryKey: Boolean(column.primary_key),
            }));
            nextTables.push({
              key: `${source.id}::${table.table_name}`,
              scopeState: table.modeling_scope?.effective_state ?? table.effective_state,
              sourceId: Number(source.id),
              sourceName,
              sourceType: source.type || "",
              tableName: table.table_name || "",
              alias: table.table_comment || "",
              rowCount: table.row_count ?? null,
              fields,
            });
          }
        }

        const modelsPayload = await dgRequest(`/v1/ontology/?project_id=${pid}`).catch(() => []);
        const models = Array.isArray(modelsPayload)
          ? modelsPayload
          : Array.isArray(modelsPayload?.models)
            ? modelsPayload.models
            : Array.isArray(modelsPayload?.items)
              ? modelsPayload.items
              : [];
        const latest = models.slice().sort((a, b) => Number(b.id || 0) - Number(a.id || 0))[0];
        const currentOntologyId = Number(latest?.id || 0);
        ontologyId.value = currentOntologyId;
        let graph = { classes: [], domains: [] };
        let mapDefs = [];
        if (currentOntologyId) {
          const [modelPayload, mappingPayload] = await Promise.all([
            dgRequest(`/v1/ontology/${currentOntologyId}?project_id=${pid}`).catch(() => null),
            dgRequest(`/v1/ontology/${currentOntologyId}/mapping-definitions?project_id=${pid}`).catch(() => null),
          ]);
          const model = modelPayload?.model_json ? modelPayload : (modelPayload?.data || {});
          graph = model?.model_json || model?.graph || model?.model || model || {};
          const rawDefs = mappingPayload?.mapping_definitions
            || mappingPayload?.data?.mapping_definitions
            || mappingPayload?.definitions
            || [];
          mapDefs = Array.isArray(rawDefs) ? rawDefs : [];
        }

        rawTables.value = nextTables;
        rawClasses.value = Array.isArray(graph.classes) ? graph.classes : [];
        rawDomains.value = Array.isArray(graph.domains) ? graph.domains : [];
        rawRelations.value = Array.isArray(graph.relationships) ? graph.relationships : Array.isArray(graph.relations) ? graph.relations : [];
        definitions.value = mapDefs;
        sourceNames.value = nameMap;
        sourceTypes.value = typeMap;

        if (!openQueueGroups.value.size && nextTables.length) {
          openQueueGroups.value = new Set(nextTables.map((table) => String(table.sourceId)));
        }
        if (!openDomains.value.size && rawClasses.value.length) {
          const firstDomainKey = (graph.classes || []).find((cls) => cls.domain_key || cls.domain)?.domain_key
            || (graph.classes || []).find((cls) => cls.domain_key || cls.domain)?.domain
            || "__ungrouped__";
          openDomains.value = new Set([firstDomainKey]);
          const firstClass = (graph.classes || []).find((cls) => (cls.domain_key || cls.domain || "__ungrouped__") === firstDomainKey);
          if (firstClass) {
            const firstName = firstClass.class_name || firstClass.entity_key || "";
            if (firstName) openObjects.value = new Set([firstName]);
          }
        }
        if (selectedTableKey.value && !nextTables.some((table) => table.key === selectedTableKey.value)) {
          selectedTableKey.value = "";
        }
        datasetReady.value = true;
      } catch (err) {
        loadError.value = err?.message || String(err);
      } finally {
        loading.value = false;
      }
    }

    function reload() {
      if (!canLeaveMapping()) return;
      selectedWireKey.value = '';
      void loadData();
    }

    onMounted(() => {
      window.addEventListener('beforeunload', warnOnLeave);
      void loadData();
      window.addEventListener("mousemove", onMouseMove);
      window.addEventListener("mouseup", stopPan);
    });

    onBeforeUnmount(() => {
      window.removeEventListener('beforeunload', warnOnLeave);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", stopPan);
    });

    return {
      t,
      loading,
      datasetReady,
      loadError,
      projectName,
      tables,
      classes,
      totalFields,
      totalAttributes,
      stats,
      mappedTableCount,
      queueGroups,
      treeDomains,
      tableNodes,
      objectNodes,
      domainClusters,
      visibleEdges,
      kindChips,
      planeStats,
      lineageTable,
      lineageClass,
      lineageTableRows,
      lineageAttrRows,
      lineageWires,
      lineagePosition,
      lineageTipVisible,
      selectedWire,
      activeDefinition,
      mappingForm,
      mappingKindOptions: MAPPING_EDIT_KINDS,
      setMappingDraftKind,
      saveMappingSettings,
      saving,
      dragState,
      dropTargetKey,
      pendingDelete,
      stepTable,
      startFieldDrag,
      endFieldDrag,
      onAttrDragOver,
      onAttrDragLeave,
      dropOnAttribute,
      onNewAttrDragOver,
      onNewAttrDragLeave,
      dropOnNewAttribute,
      projDrag,
      projDrop,
      orbitDrag,
      startProjectionNodeDrag,
      startProjectionFieldDrag,
      startProjectionFieldDragByKey,
      drillToLineage,
      startMappingPick,
      mappingPickKey,
      pickHint,
      askRemoveField,
      selectWire,
      changeMappingKind,
      changeFieldKind,
      removeSelectedWire,
      dismissMenus,
      flattened, doneTables,
      sourceChip: computed(() => activeTable.value || (tables.value.length && new Set(tables.value.map(t => t.sourceId)).size === 1 ? tables.value[0] : null)),
      hasFormChanges,
      normalizeKind,
      dialog,
      editing,
      form,
      formError,
      dialogSaving,
      confirmBox,
      confirmBusy,
      runConfirm,
      cancelConfirm,
      remapDraft,
      readRemapDraft,
      onlyUnresolved,
      cardMenu,
      toggleCardMenu,
      mappingFocus,
      setMappingFocus,
      focusObjectName,
      focusObjectByClass,
      objectFocusSearch,
      focusObject,
      focusObjectList,
      focusObjectSources,
      focusObjectStats,
      unresolvedCount,
      doneCount,
      markTableDone,
      toggleUnresolved,
      datasetOpen,
      datasetBusy,
      datasetResult,
      datasetError,
      datasetForm,
      datasetFields,
      datasetSource,
      datasetKeyOptions,
      datasetValid,
      openInstanceDataset,
      closeInstanceDataset,
      changeDatasetTable,
      toggleDatasetColumn,
      toggleList,
      addDatasetMember,
      removeDatasetMember,
      runInstanceDataset,
      dialogTitle,
      openEditDomain,
      openEditClass,
      openEditAttribute,
      askDeleteDomain,
      askDeleteClass,
      askDeleteAttribute,
      allDomains,
      ATTR_TYPES,
      attrTypeOptions,
      openNewDomain,
      openNewClass,
      openNewAttribute,
      closeDialog,
      submitDialog,
      activeKind,
      viewTab,
      scale,
      queueSearch,
      treeSearch,
      openQueueGroups,
      openTables,
      openDomains,
      openObjects,
      focusedFieldKey,
      focusedAttrKey,
      selectedTableKey,
      selectedClassName,
      activeTable,
      stageEl,
      stageStyle,
      scene,
      hoverEndpoint,
      dragging,
      CANVAS_W: PROJ_W,
      CANVAS_H: PROJ_H,
      toggleQueueGroup,
      toggleTable,
      toggleDomain,
      toggleObject,
      selectTable,
      selectObject,
      focusField,
      focusAttribute,
      goBack,
      fitCanvas,
      zoomBy,
      onWheel,
      startPan,
      reload,
      notReady,
    };
  },
});
