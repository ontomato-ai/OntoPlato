import { computed, defineComponent, h, shallowRef, watch } from 'vue';
import { useMember, useMemberOutput } from '@ontomato/sdk/panel';
import WorkbenchRelationGraph from '@/views/project-workbench/WorkbenchRelationGraph.vue';
import ProjectionCanvas from '@/views/project-workbench/manual-canvas/ProjectionCanvas.vue';
import { graphSnapshot } from './graph-data.mjs';

export { ProjectionCanvas };
export const RelationGraph = defineComponent({
  name: 'GewuRelationGraph', inheritAttrs: false,
  setup(_, { attrs }) {
    const { data } = useMember();
    const nodes = data.use('nodes');
    const edges = data.use('edges');
    const graph = computed(() => graphSnapshot(nodes.value, edges.value));
    const node = shallowRef(null), edge = shallowRef(null);
    useMemberOutput('selectedNode', () => node.value);
    useMemberOutput('selectedEdge', () => edge.value);
    function clear() { node.value = edge.value = null; }
    watch(graph, clear, { flush: 'sync' });
    return () => {
      const model = graph.value;
      if (model.message) return h('p', { role: 'status' }, model.message);
      return h(WorkbenchRelationGraph, {
        ...attrs, graphData: model, domains: model.domains,
        getDomainName: id => model.domains.find(d => d.id === id)?.name || id,
        getDomainColor: id => model.domains.find(d => d.id === id)?.color || WorkbenchRelationGraph.props.getDomainColor.default(id),
        relationLayoutMode: 'semantic', initialDomainFrames: true,
        canEdit: false, autoSave: false, showCommands: false,
        highlightedNodeId: node.value?.primaryKey || '', highlightedRelationId: edge.value?.primaryKey || '',
        onNodeClick(row) { edge.value = null; node.value = { className: 'platform:ObjectType', primaryKey: row.class_name }; },
        onRelationClick(row) { node.value = null; edge.value = { className: 'platform:Relationship', primaryKey: row.relationship_key }; },
        onCanvasEmptyClick: clear
      });
    };
  }
});
