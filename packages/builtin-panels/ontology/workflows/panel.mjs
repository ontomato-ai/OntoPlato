import { computed, nextTick } from "vue";
import {
  mountPanel,
  usePanelBack,
  usePanelContext,
  usePanelOutput,
} from "@ontomato/sdk/panel";

const NODE_WIDTH = 136;
const COLUMN_GAP = 20;
const LEVEL_GAP = 92;
const PERFORMER_MESSAGE_KEYS = new Map([
  ["human", "node.performerValue.human"],
  ["service", "node.performerValue.service"],
  ["agent", "node.performerValue.agent"],
]);

function presetLayout(nodes, transitions, startNode = null) {
  if (!nodes.length) return [];
  const ids = nodes.map(node => node.id);
  const nodeOrder = new Map(ids.map((id, index) => [id, index]));
  const levels = new Map();
  if (startNode && ids.includes(startNode)) levels.set(startNode, 0);
  for (let pass = 0; pass <= nodes.length; pass += 1) {
    let changed = false;
    for (const edge of transitions) {
      if (!ids.includes(edge.from) || !ids.includes(edge.to)) continue;
      if ((nodeOrder.get(edge.from) ?? 0) >= (nodeOrder.get(edge.to) ?? 0)) continue;
      const sourceLevel = levels.get(edge.from);
      if (sourceLevel === undefined) continue;
      const next = sourceLevel + 1;
      if ((levels.get(edge.to) ?? -1) < next) {
        levels.set(edge.to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  let freeLevel = Math.max(-1, ...levels.values()) + 1;
  for (const id of ids) {
    if (!levels.has(id)) levels.set(id, freeLevel++);
  }
  const rowByLevel = new Map();
  const rows = new Map();
  const rowCounts = new Map();
  for (const node of nodes) {
    const level = levels.get(node.id) ?? 0;
    const row = rowByLevel.get(level) ?? 0;
    rowByLevel.set(level, row + 1);
    rowCounts.set(level, row + 1);
    rows.set(node.id, row);
  }
  const maxRows = Math.max(1, ...rowCounts.values());
  const levelWidth = NODE_WIDTH + COLUMN_GAP;
  return nodes.map(node => {
    const level = levels.get(node.id) ?? 0;
    const row = rows.get(node.id) ?? 0;
    const centeredOffset = ((maxRows - (rowCounts.get(level) ?? 1)) * levelWidth) / 2;
    return {
      ...node,
      x: 24 + centeredOffset + row * levelWidth,
      y: 24 + level * LEVEL_GAP,
      tone: node.tone ?? (node.id === startNode ? "accent" : "default"),
    };
  });
}

function normalizeGraph(raw) {
  const field = raw?.fields?.graph ?? raw?.graph ?? raw;
  const graph = field?.kind === "json" ? field.value : field;
  const rawDescription = raw?.fields?.viewDescription ?? graph?.description ?? null;
  const description = typeof rawDescription === "string" && rawDescription.trim()
    ? rawDescription
    : null;
  const rawVersion = raw?.fields?.viewVersion ?? graph?.viewVersion ?? null;
  const viewVersion = typeof rawVersion === "number" && Number.isFinite(rawVersion) && rawVersion > 0
    ? rawVersion
    : (typeof rawVersion === "string" && /^[1-9]\d*$/.test(rawVersion.trim()) ? Number(rawVersion.trim()) : null);
  const rawStatus = raw?.fields?.viewStatus ?? graph?.viewStatus ?? null;
  const viewStatus = typeof rawStatus === "string" && rawStatus.trim() ? rawStatus.trim() : null;
  const rawRevision = raw?.fields?.viewRevision ?? graph?.viewRevision ?? null;
  const viewRevision = typeof rawRevision === "string" && rawRevision.trim() ? rawRevision.trim() : null;
  const schema = typeof graph?.schema === "string" && graph.schema.trim() ? graph.schema.trim() : null;
  const startNode = typeof graph?.startNode === "string" && graph.startNode.trim() ? graph.startNode.trim() : null;
  const nodes = Array.isArray(graph?.nodes)
    ? graph.nodes.filter(node => node && typeof node === "object" && typeof node.id === "string" && node.id.trim())
    : [];
  const transitions = Array.isArray(graph?.transitions)
    ? graph.transitions
    : Array.isArray(graph?.edges) ? graph.edges : [];
  return {
    ...(graph && typeof graph === "object" ? graph : {}),
    label: typeof raw?.label === "string" && raw.label.trim()
      ? raw.label
      : (typeof graph?.label === "string" && graph.label.trim() ? graph.label : null),
    description,
    viewRevision,
    viewStatus,
    viewVersion,
    schema,
    startNode,
    nodes,
    transitions,
  };
}

function isReadableV2Graph(graph) {
  return Boolean(
    graph
    && graph.schema === "ontomato.workflow.v2"
    && Array.isArray(graph.nodes)
    && graph.nodes.length > 0,
  );
}

function looksLikeStructuredValidationError(message) {
  if (typeof message !== "string") return true;
  const trimmed = message.trim();
  if (!trimmed) return true;
  if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
    try {
      const parsed = JSON.parse(trimmed);
      if (parsed && typeof parsed === "object") return true;
    } catch {
      // Fall through to validator token matching for truncated or multiline payloads.
    }
  }
  return /\b(invalid_union|invalid_type|unrecognized_keys|zoderror|unionErrors|invalid_literal)\b/i.test(trimmed)
    || /"code"\s*:\s*"invalid_/.test(trimmed);
}

function edgeList(transitions) {
  return transitions.flatMap((edge, index) => {
    if (!edge || typeof edge.from !== "string" || typeof edge.to !== "string") return [];
    return [{
      id: `${edge.from}:${edge.to}:${edge.outcome ?? "completed"}:${index}`,
      source: edge.from,
      target: edge.to,
      outcome: edge.outcome ?? "completed",
      guard: edge.guard ?? null,
      isDefault: edge.isDefault === true,
      priority: edge.priority ?? 0,
      raw: edge,
      tone: edge.isDefault ? "neighbor" : edge.guard ? "accent" : "default",
    }];
  });
}

function placedLines(nodes, edges) {
  const byId = new Map(nodes.map(node => [node.id, node]));
  return edges.flatMap(edge => {
    const source = byId.get(edge.source);
    const target = byId.get(edge.target);
    if (!source || !target) return [];
    const x1 = source.x + NODE_WIDTH / 2;
    const y1 = source.y + 58;
    const x2 = target.x + NODE_WIDTH / 2;
    const y2 = target.y;
    const bend = Math.max(28, Math.abs(y2 - y1) * 0.42);
    return [{
      ...edge,
      x1,
      y1,
      x2,
      y2,
      path: `M ${x1} ${y1} C ${x1} ${y1 + bend}, ${x2} ${y2 - bend}, ${x2} ${y2}`,
      labelX: (x1 + x2) / 2,
      labelY: (y1 + y2) / 2,
    }];
  });
}

function graphDimensions(nodes) {
  return {
    width: Math.max(320, ...nodes.map(node => node.x + NODE_WIDTH + 24)),
    height: Math.max(180, ...nodes.map(node => node.y + 82)),
  };
}

function nodeTitle(node) {
  return String(node?.name ?? node?.id ?? "—");
}

function eligibleSummary(eligible) {
  if (!eligible) return "—";
  if (eligible.kind === "role") return `role · ${eligible.roleCode}`;
  if (eligible.kind === "principal") return `principal · ${eligible.id}`;
  return String(eligible.kind);
}

function expansionSummary(expansion) {
  if (!expansion) return "none";
  if (expansion.kind === "items") return `items · ${expansion.source}`;
  if (expansion.kind === "outcomes") {
    return `outcomes · ${expansion.sourceNode} · ${expansion.selection}`;
  }
  return String(expansion.kind);
}

function selectorSummary(selector) {
  if (!selector || selector.kind === "none") return "—";
  if (selector.kind === "rule") return `rule · ${selector.metricViewId ?? "—"}`;
  if (selector.kind === "agent") return `agent · ${selector.agentId ?? "—"}`;
  return String(selector.kind);
}

function valueText(value) {
  if (value === null || value === undefined || value === "") return "—";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function performerText(t, performer) {
  const key = PERFORMER_MESSAGE_KEYS.get(performer);
  return key ? t(key) : valueText(performer);
}

await mountPanel({
  setup() {
    const panel = usePanelContext();
    const { instance, t } = panel;
    const state = instance.state.values;

    const viewing = computed(() => state.value.viewing ?? null);
    const viewingKey = computed(() => viewing.value?.primaryKey ?? "");
    const viewRevision = computed(() => String(state.value.viewRevision ?? "draft"));
    const viewTab = computed({
      get: () => (state.value.viewTab === "permissions" ? "permissions" : "graph"),
      set: (value) => instance.state.set("viewTab", value === "permissions" ? "permissions" : "graph"),
    });
    const inspectingGrants = computed(() => state.value.inspectingGrants ?? null);
    const inspectingGrantsKey = computed(() => inspectingGrants.value?.primaryKey ?? "");
    const workflowGraph = computed(() => state.value.workflowGraph ?? null);
    const graphLoading = computed(() => state.value.graphLoading === true);
    const graphError = computed(() => state.value.graphError || "");
    const selectedNodeId = computed(() => state.value.selectedGraphNode ?? "");
    const selectedEdgeId = computed(() => state.value.selectedGraphEdge ?? "");
    const viewLabel = computed(() =>
      workflowGraph.value?.label
      ?? (viewingKey.value ? instance.objectName("platform:Workflow", viewingKey.value) : null));
    const viewDialogTitle = computed(() => {
      if (!viewLabel.value) return t("view.title");
      if (viewRevision.value === "draft") return t("view.titleDraft", { name: viewLabel.value });
      return t(
        workflowGraph.value?.viewStatus === "INACTIVE" ? "view.titleInactive" : "view.titleActive",
        { name: viewLabel.value },
      );
    });
    const viewSourceText = computed(() => {
      if (viewRevision.value === "draft") return t("view.sourceDraft");
      const inactive = workflowGraph.value?.viewStatus === "INACTIVE";
      const version = workflowGraph.value?.viewVersion;
      if (typeof version === "number" && Number.isFinite(version) && version > 0) {
        return t(inactive ? "view.sourceInactive" : "view.sourceActive", { version });
      }
      return t(inactive ? "view.sourceInactiveUnknownVersion" : "view.sourceActiveUnknownVersion");
    });
    const grantsDialogTitle = computed(() => {
      const ref = inspectingGrants.value;
      const name = ref?.primaryKey ? instance.objectName("platform:Workflow", ref.primaryKey) : null;
      return name ? t("grants.titleNamed", { name }) : t("grants.title");
    });

    function readGrantGroup(member) {
      const status = usePanelOutput(member, "status");
      const loadedCount = usePanelOutput(member, "loadedCount");
      return computed(() => {
        const currentStatus = status.value;
        const count = typeof loadedCount.value === "number" ? loadedCount.value : 0;
        const loading = currentStatus === null || currentStatus === "awaiting" || currentStatus === "loading";
        const error = currentStatus === "error" || currentStatus === "forbidden";
        return { count, loading, error };
      });
    }

    const grantGroups = {
      caseScoped: readGrantGroup("grantCaseScopedSteps"),
      inForce: readGrantGroup("grantInForce"),
      superseded: readGrantGroup("grantSuperseded"),
      direct: readGrantGroup("grantDirect"),
    };

    const grantStates = computed(() => ({
      caseScoped: grantGroups.caseScoped.value,
      inForce: grantGroups.inForce.value,
      superseded: grantGroups.superseded.value,
      direct: grantGroups.direct.value,
    }));
    const grantsLoading = computed(() =>
      grantStates.value.caseScoped.loading
      || grantStates.value.inForce.loading
      || grantStates.value.superseded.loading
      || grantStates.value.direct.loading);
    const grantsError = computed(() =>
      grantStates.value.caseScoped.error
      || grantStates.value.inForce.error
      || grantStates.value.superseded.error
      || grantStates.value.direct.error);
    const grantsHasWorkflowAuthority = computed(() =>
      grantStates.value.caseScoped.count > 0
      || grantStates.value.inForce.count > 0
      || grantStates.value.superseded.count > 0);
    const grantsEmpty = computed(() => !grantsLoading.value && !grantsError.value && !grantsHasWorkflowAuthority.value);

    function readableGraphError(answer) {
      if (!answer) return t("graph.loadFailed");
      if (answer.status === "forbidden") return t("graph.forbidden");
      const code = answer.status === "error" ? answer.error?.code : undefined;
      if (code === "WORKFLOW_NOT_FOUND") return t("graph.notFound");
      if (code === "PANEL_READ_OWNER_RESPONSE_INVALID" || code === "PANEL_READ_INPUT_INVALID") {
        return t("graph.invalidDefinition");
      }
      const raw = answer.status === "error" && typeof answer.error?.message === "string"
        ? answer.error.message.trim()
        : "";
      if (!raw) return t("graph.loadFailed");
      if (looksLikeStructuredValidationError(raw)) return t("graph.invalidDefinition");
      return raw;
    }

    async function loadWorkflowGraph(ref, revision = viewRevision.value) {
      instance.state.setState({
        workflowGraph: null,
        graphLoading: true,
        graphError: "",
        selectedGraphNode: null,
        selectedGraphEdge: null,
      });
      try {
        await nextTick();
        const context = await instance.memberContext(
          revision === "published" ? "publishedGraphSource" : "draftGraphSource",
        );
        const answer = await context.data.read("record", {}, { primaryKey: ref.primaryKey });
        if (answer.status !== "ready") {
          instance.state.setState({
            graphLoading: false,
            graphError: readableGraphError(answer),
          });
          return;
        }
        const normalized = normalizeGraph(answer.value);
        instance.state.setState({
          workflowGraph: normalized,
          graphLoading: false,
          graphError: isReadableV2Graph(normalized) ? "" : t("graph.unavailable"),
        });
      } catch (error) {
        const message = error instanceof Error ? error.message.trim() : "";
        instance.state.setState({
          graphLoading: false,
          graphError: !message
            ? t("graph.loadFailed")
            : looksLikeStructuredValidationError(message)
              ? t("graph.invalidDefinition")
              : message,
        });
      }
    }

    async function openView(ref, revision) {
      if (!ref?.primaryKey) return;
      instance.state.setState({
        viewRevision: revision,
        viewTab: "graph",
        viewing: ref,
        inspectingGrants: null,
        selectedScenario: null,
        selectedGraphNode: null,
        selectedGraphEdge: null,
      });
      await loadWorkflowGraph(ref, revision);
    }

    function closeView() {
      instance.state.setState({
        viewing: null,
        workflowGraph: null,
        selectedGraphNode: null,
        selectedGraphEdge: null,
        graphError: "",
      });
    }

    function onDraftPublished(outcome) {
      if (outcome?.kind !== "success") return;
      closeView();
    }

    const hasReadableGraph = computed(() => isReadableV2Graph(workflowGraph.value));
    const graphNodes = computed(() => {
      const graph = workflowGraph.value;
      return isReadableV2Graph(graph) ? presetLayout(graph.nodes, graph.transitions, graph.startNode) : [];
    });
    const graphEdges = computed(() =>
      isReadableV2Graph(workflowGraph.value) ? edgeList(workflowGraph.value.transitions) : []);
    const graphLines = computed(() =>
      placedLines(graphNodes.value, graphEdges.value).map(line => ({
        ...line,
        label: edgeLabel(line),
      })));
    const graphBounds = computed(() => graphDimensions(graphNodes.value));
    const graphWidth = computed(() => graphBounds.value.width);
    const graphHeight = computed(() => graphBounds.value.height);
    const selectedNode = computed(() => workflowGraph.value?.nodes.find(node => node.id === selectedNodeId.value) ?? null);
    const selectedEdge = computed(() => graphLines.value.find(edge => edge.id === selectedEdgeId.value) ?? null);
    const nodeDialogOpen = computed({
      get: () => Boolean(selectedNode.value),
      set: open => {
        if (!open) instance.state.set("selectedGraphNode", null);
      },
    });
    const selectedNodeFields = computed(() => {
      const node = selectedNode.value;
      if (!node) return [];
      const actor = node.actor;
      const fields = [
        { label: t("node.name"), value: nodeTitle(node) },
        { label: t("node.id"), value: String(node.id ?? "—") },
        { label: t("node.kind"), value: valueText(node.kind) },
        { label: t("node.performer"), value: performerText(t, node.performer) },
        { label: t("node.capability"), value: valueText(node.capability) },
        { label: t("node.completion"), value: valueText(node.completionPolicy) },
        { label: t("node.invocation"), value: valueText(node.invocationMode ?? node.startPolicy) },
        { label: t("node.identity"), value: valueText(node.executionIdentity) },
      ];
      if (actor) {
        fields.push(
          { label: t("node.eligible"), value: eligibleSummary(actor.eligible) },
          { label: t("node.expansion"), value: expansionSummary(actor.expansion) },
          { label: t("node.dispatch"), value: valueText(actor.dispatch) },
          { label: t("node.selector"), value: selectorSummary(actor.selector) },
          { label: t("node.multiplicity"), value: valueText(actor.multiplicity) },
        );
      }
      if (node.agent) {
        fields.push(
          { label: t("node.agent"), value: valueText(node.agent.id) },
          { label: t("node.instruction"), value: valueText(node.agent.instruction) },
        );
      }
      if (node.wait) {
        fields.push({ label: t("node.wait"), value: `${valueText(node.wait.durationSeconds)} s` });
      }
      return fields;
    });
    const selectedNodeInput = computed(() => {
      const input = selectedNode.value?.input;
      return input && typeof input === "object" && Object.keys(input).length > 0 ? input : null;
    });
    const selectedEdgeFields = computed(() => {
      const edge = selectedEdge.value;
      if (!edge) return [];
      return [
        { label: t("edge.from"), value: edge.source },
        { label: t("edge.to"), value: edge.target },
        { label: t("edge.outcome"), value: t(`edge.${edge.outcome}`) },
        { label: t("edge.priority"), value: String(edge.priority) },
        { label: t("edge.isDefault"), value: edge.isDefault ? t("edge.yes") : t("edge.no") },
        { label: t("edge.guard"), value: valueText(edge.guard) },
      ];
    });

    function edgeLabel(edge) {
      const outcome = t(`edge.${edge.outcome}`);
      if (edge.guard) return `${outcome} · ${t("edge.condition")}`;
      if (edge.outcome !== "completed") return outcome;
      if (edge.isDefault) return t("edge.default");
      return "";
    }

    function selectGraphNode(id) {
      instance.state.set("selectedGraphNode", id || null);
    }

    function closeNode() {
      instance.state.set("selectedGraphNode", null);
    }

    function selectEdge(edge) {
      instance.state.set("selectedGraphEdge", edge.id);
    }

    const edgeDialogOpen = computed({
      get: () => Boolean(selectedEdge.value),
      set: open => {
        if (!open) instance.state.set("selectedGraphEdge", null);
      },
    });

    function closeEdge() {
      instance.state.set("selectedGraphEdge", null);
    }

    function openGrants(ref) {
      if (!ref?.primaryKey) return;
      instance.state.setState({ inspectingGrants: ref, viewing: null, selectedScenario: null });
    }

    function closeGrants() {
      instance.state.set("inspectingGrants", null);
    }

    usePanelBack(() => Boolean(viewing.value), closeView, { pushHistory: false });
    usePanelBack(() => Boolean(selectedNode.value), closeNode, { pushHistory: false });
    usePanelBack(() => Boolean(selectedEdge.value), closeEdge, { pushHistory: false });
    usePanelBack(() => Boolean(inspectingGrants.value), closeGrants, { pushHistory: false });

    const viewDialogOpen = computed({
      get: () => Boolean(viewing.value),
      set: open => {
        if (!open) closeView();
      },
    });
    const grantsDialogOpen = computed({
      get: () => Boolean(inspectingGrants.value),
      set: open => {
        if (!open) closeGrants();
      },
    });

    function onRowAction({ id, ref }) {
      if (id === "viewPublished") void openView(ref, "published");
      if (id === "viewDraft") void openView(ref, "draft");
    }

    return {
      t,
      refreshing: instance.refreshing,
      viewingKey,
      viewRevision,
      viewTab,
      viewSourceText,
      viewDialogOpen,
      viewDialogTitle,
      inspectingGrantsKey,
      grantsDialogOpen,
      grantsDialogTitle,
      grantStates,
      grantsLoading,
      grantsError,
      grantsHasWorkflowAuthority,
      grantsEmpty,
      onDraftPublished,
      openGrants,
      onRowAction,
      refresh: () => instance.refreshObjects(),
      workflowGraph,
      hasReadableGraph,
      graphNodes,
      graphEdges,
      graphLines,
      graphWidth,
      graphHeight,
      graphLoading,
      graphError,
      selectedNodeId,
      selectedNode,
      selectedNodeFields,
      selectedNodeInput,
      nodeDialogOpen,
      nodeLabel: nodeTitle,
      performerText: performer => performerText(t, performer),
      selectGraphNode,
      selectedEdge,
      selectedEdgeFields,
      edgeDialogOpen,
      selectEdge,
      pretty: value => JSON.stringify(value, null, 2),
    };
  },
});
