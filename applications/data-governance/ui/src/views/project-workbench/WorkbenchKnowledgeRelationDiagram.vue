<template>
  <div class="knowledge-relation-diagram">
    <div class="relation-diagram-canvas">
      <div class="relation-diagram-node relation-diagram-node--subject">
        <span class="relation-diagram-role">{{ $t('起点对象') }}</span>
        <strong class="relation-diagram-name">{{ subjectLabel }}</strong>
        <em
          v-if="subjectId"
          class="relation-diagram-id"
        >
          #{{ subjectId }}
        </em>
      </div>
      <div class="relation-diagram-arrow">
        <span class="relation-diagram-predicate">{{ predicateLabel }}</span>
        <svg
          viewBox="0 0 100 12"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <line
            x1="0"
            y1="6"
            x2="91"
            y2="6"
          />
          <polygon points="91,6 79,1 79,11" />
        </svg>
      </div>
      <div class="relation-diagram-node relation-diagram-node--object">
        <span class="relation-diagram-role">{{ $t('终点对象') }}</span>
        <strong class="relation-diagram-name">{{ targetLabel }}</strong>
        <em
          v-if="targetId"
          class="relation-diagram-id"
        >
          #{{ targetId }}
        </em>
      </div>
    </div>
    <div
      v-if="relationType || summary"
      class="relation-diagram-footer"
    >
      <span
        v-if="relationType"
        class="relation-diagram-type-chip"
      >
        {{ relationType }}
      </span>
      <p v-if="summary">
        {{ summary }}
      </p>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  subject: { type: String, default: '' },
  subjectId: { type: [Number, String], default: null },
  predicate: { type: String, default: '' },
  target: { type: String, default: '' },
  targetId: { type: [Number, String], default: null },
  relationType: { type: String, default: '' },
  summary: { type: String, default: '' },
})

const subjectLabel = computed(() => (
  String(props.subject || '').trim() || (props.subjectId ? t('对象 #{0}', [props.subjectId]) : t('未解析起点'))
))
const targetLabel = computed(() => (
  String(props.target || '').trim() || (props.targetId ? t('对象 #{0}', [props.targetId]) : t('未解析终点'))
))
const predicateLabel = computed(() => String(props.predicate || '').trim() || t('关联'))
</script>

<style scoped>
.knowledge-relation-diagram {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}

.relation-diagram-canvas {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 74px minmax(0, 1fr);
  gap: 10px;
  align-items: center;
  padding: 14px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background:
    radial-gradient(circle, rgba(148, 163, 184, .14) 1px, transparent 1.2px) 0 0 / 14px 14px,
    #f8fafc;
}

.relation-diagram-node {
  min-width: 0;
  display: grid;
  justify-items: center;
  gap: 3px;
  padding: 10px 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .05);
}

.relation-diagram-node--subject {
  border-color: #c7d2fe;
  background: #f5f7ff;
}

.relation-diagram-node--object {
  border-color: #bae6fd;
  background: #f4faff;
}

.relation-diagram-role {
  padding: 0 7px;
  border-radius: 999px;
  color: #64748b;
  font-size: 10px;
  font-weight: 700;
  line-height: 17px;
}

.relation-diagram-node--subject .relation-diagram-role {
  background: #eef2ff;
  color: #4f46e5;
}

.relation-diagram-node--object .relation-diagram-role {
  background: #e0f2fe;
  color: #0369a1;
}

.relation-diagram-name {
  min-width: 0;
  max-width: 100%;
  color: #0f172a;
  font-size: 13px;
  font-weight: 800;
  line-height: 18px;
  text-align: center;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.relation-diagram-id {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
  line-height: 14px;
}

.relation-diagram-arrow {
  position: relative;
  display: grid;
  justify-items: center;
  gap: 2px;
}

.relation-diagram-predicate {
  max-width: 74px;
  padding: 1px 8px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 11px;
  font-weight: 800;
  line-height: 18px;
  text-align: center;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.relation-diagram-arrow svg {
  width: 100%;
  height: 12px;
  display: block;
}

.relation-diagram-arrow line {
  stroke: #94a3b8;
  stroke-width: 1.6;
  vector-effect: non-scaling-stroke;
}

.relation-diagram-arrow polygon {
  fill: #94a3b8;
}

.relation-diagram-footer {
  min-width: 0;
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 6px;
}

.relation-diagram-type-chip {
  flex: none;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
}

.relation-diagram-footer p {
  min-width: 0;
  margin: 0;
  color: #475569;
  font-size: 11px;
  line-height: 18px;
}
</style>
