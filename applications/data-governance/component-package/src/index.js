import { computed, defineComponent, h, mergeProps, shallowRef } from "vue";
import { useMember, useMemberOutput } from "@ontomato/sdk/panel";
import ProjectionCanvasSfc from "../../ui/src/views/project-workbench/manual-canvas/ProjectionCanvas.vue";
import RelationGraphSfc from "../../ui/src/views/project-workbench/WorkbenchRelationGraph.vue";
export const DgButton = defineComponent({
  name: "DgButton",
  props: {
    type: { type: String, default: "default" },
    size: { type: String, default: "middle" },
    disabled: { type: Boolean, default: false },
    loading: { type: Boolean, default: false },
    danger: { type: Boolean, default: false },
  },
  setup(props, { slots, attrs }) {
    return () =>
      h(
        "button",
        {
          ...attrs,
          type: "button",
          disabled: props.disabled || props.loading,
          class: ["dg-btn", `dg-btn--${props.type}`, `dg-btn--${props.size}`, props.danger && "is-danger", attrs.class],
        },
        slots.default ? slots.default() : [],
      );
  },
});

export const DgTooltip = defineComponent({
  name: "DgTooltip",
  props: {
    title: { type: String, default: "" },
    open: { type: Boolean, default: undefined },
    placement: { type: String, default: "top" },
    overlayClassName: { type: String, default: "" },
    trigger: { type: [String, Array], default: undefined },
  },
  setup(props, { slots }) {
    return () => {
      const children = slots.default ? slots.default() : [];
      if (props.open && slots.title) {
        return h("span", { class: ["dg-tooltip-host", props.overlayClassName] }, [
          ...children,
          h("div", { class: "dg-tooltip-pop", role: "tooltip" }, slots.title()),
        ]);
      }
      if (props.title) {
        return h("span", { title: props.title, style: "display:contents" }, children);
      }
      return children;
    };
  },
});

// Keep native event arguments, exposed methods and prop declarations intact.
export const ProjectionCanvas = ProjectionCanvasSfc;
export const RelationGraph = defineComponent({
  name: "DatagovRelationGraphProjection", inheritAttrs: false,
  props: RelationGraphSfc.props,
  setup(props, { attrs, slots, expose }) {
    const member = useMember();
    const nodes = member.data.use("nodes"), edges = member.data.use("edges");
    const rows = state => state.status === "empty" ? [] : state.value;
    const selectedNode = shallowRef(null), selectedEdge = shallowRef(null), canvas = shallowRef(null);
    useMemberOutput("selectedNode", () => selectedNode.value);
    useMemberOutput("selectedEdge", () => selectedEdge.value);
    expose({ get canvas() { return canvas.value; } });
    const graph = computed(() => ({
      classes: rows(nodes.value).map(({ primaryKey, fields, label }) => ({ ...fields, class_name: primaryKey, class_alias: label || fields.showName || primaryKey })),
      relationships: rows(edges.value).map(({ primaryKey, fields, label }) => ({ ...fields, relationship_key: primaryKey, label, from_class: fields.fromclass, to_class: fields.toclass }))
    }));
    return () => {
      for (const state of [nodes.value, edges.value]) {
        if (state.status !== "ready" && state.status !== "empty") return h("p", { role: "status" }, state.status === "loading" ? "正在读取本体图谱…" : state.status === "forbidden" ? "无权查看此图谱数据" : "图谱数据暂不可用");
      }
      if (!graph.value.classes.length) return h("p", { role: "status" }, "当前可见范围内没有本体对象");
      return h(RelationGraphSfc, mergeProps({ ...props, ref: canvas, graphData: graph.value,
        onNodeClick: row => { selectedEdge.value = null; selectedNode.value = { className: "platform:ObjectType", primaryKey: row.class_name }; },
        onRelationClick: row => { selectedNode.value = null; selectedEdge.value = { className: "platform:Relationship", primaryKey: row.relationship_key }; },
        onCanvasEmptyClick: () => { selectedNode.value = selectedEdge.value = null; }
      }, attrs), slots);
    };
  }
});

export default { ProjectionCanvas, RelationGraph };
