<script setup>
import { computed } from 'vue'
import {
  ApartmentOutlined,
  ArrowRightOutlined,
  BranchesOutlined,
  FolderOutlined,
} from '@ant-design/icons-vue'
import { t } from '@/i18n'

const props = defineProps({
  domain: { type: Object, required: true },
  subdomains: { type: Array, default: () => [] },
  objects: { type: Array, default: () => [] },
  relations: { type: Array, default: () => [] },
})

const emit = defineEmits(['select-domain', 'select-object'])

const relatedRelations = computed(() => {
  const objectKeys = new Set(props.objects.map(object => String(object.key || '')))
  return props.relations.filter(relation => (
    objectKeys.has(String(relation.sourceObjectKey || ''))
    || objectKeys.has(String(relation.targetObjectKey || ''))
  ))
})

const directObjectCount = computed(() => {
  if (props.domain.entityKey === '__unassigned__') {
    return props.objects.length
  }
  return props.objects.filter(object => String(object.domainKey || '') === String(props.domain.entityKey || '')).length
})
</script>

<template>
  <section class="domain-overview">
    <header class="domain-overview__header">
      <div class="domain-overview__identity">
        <span class="domain-overview__kicker"><FolderOutlined />{{ $t('业务域定义') }}</span>
        <h2>{{ domain.title }}</h2>
        <span class="domain-overview__path">{{ domain.hierarchyPath }}</span>
        <p v-if="domain.description">{{ domain.description }}</p>
      </div>
    </header>

    <section class="domain-overview__form">
      <div><label>{{ $t('层级路径') }}</label><strong>{{ domain.hierarchyPath }}</strong></div>
      <div><label>{{ $t('直属对象') }}</label><strong>{{ $t('\u007b0\u007d 个对象', [directObjectCount]) }}</strong></div>
      <div><label>{{ $t('范围对象') }}</label><strong>{{ $t('\u007b0\u007d 个对象', [objects.length]) }}</strong></div>
      <div><label>{{ $t('相关关系') }}</label><strong>{{ $t('\u007b0\u007d 条关系', [relatedRelations.length]) }}</strong></div>
    </section>

    <section class="domain-overview__status">
      <div class="domain-overview__section-heading">
        <div><strong>{{ $t('治理状态') }}</strong><span>{{ $t('项目主本体工作副本') }}</span></div>
        <span>{{ domain.synthetic ? $t('系统归类') : $t('已纳入治理') }}</span>
      </div>
      <div class="domain-overview__status-grid">
        <div><strong>{{ domain.synthetic ? $t('未分域') : $t('工作副本') }}</strong><small>{{ domain.synthetic ? $t('对象尚未归属业务域') : $t('当前业务域定义可继续治理') }}</small></div>
        <div><strong>{{ $t('发布状态') }}</strong><small>{{ $t('随本体版本统一审查，未发布版本不会被外部消费') }}</small></div>
        <div><strong>{{ $t('对象边界') }}</strong><small>{{ $t('\u007b0\u007d 个范围对象，\u007b1\u007d 个直属子域', [objects.length, subdomains.length]) }}</small></div>
      </div>
    </section>

    <div class="domain-overview__body" :class="{ 'domain-overview__body--single': !subdomains.length }">
      <section v-if="subdomains.length" class="domain-overview__section">
        <div class="domain-overview__section-heading">
          <div><BranchesOutlined /><strong>{{ $t('子业务域') }}</strong></div>
          <span>{{ $t('\u007b0\u007d 个', [subdomains.length]) }}</span>
        </div>
        <div class="domain-overview__rows domain-overview__rows--bounded">
          <button
            v-for="subdomain in subdomains"
            :key="subdomain.key"
            type="button"
            class="domain-overview__row"
            @click="emit('select-domain', subdomain.entityKey)"
          >
            <span class="domain-overview__row-copy">
              <strong>{{ subdomain.title }}</strong>
              <small>{{ $t('\u007b0\u007d 个对象', [subdomain.objectCount]) }}</small>
            </span>
            <ArrowRightOutlined />
          </button>
        </div>
      </section>

      <section class="domain-overview__section">
        <div class="domain-overview__section-heading">
          <div><ApartmentOutlined /><strong>{{ $t('范围内对象') }}</strong></div>
          <span>{{ $t('\u007b0\u007d 个', [objects.length]) }}</span>
        </div>
        <div v-if="objects.length" class="domain-overview__rows domain-overview__rows--bounded">
          <button
            v-for="object in objects"
            :key="object.key"
            type="button"
            class="domain-overview__row"
            @click="emit('select-object', object.key)"
          >
            <ApartmentOutlined class="domain-overview__object-icon" />
            <span class="domain-overview__row-copy">
              <strong>{{ object.name }}</strong>
              <small>{{ $t('\u007b0\u007d · \u007b1\u007d 个属性 · \u007b2\u007d 个映射', [object.domainName, object.attributeCount, object.mappingCount || 0]) }}</small>
            </span>
            <ArrowRightOutlined />
          </button>
        </div>
        <a-empty v-else :image="false" :description="$t('该业务域下暂无对象')" />
      </section>
    </div>
  </section>
</template>

<style scoped>
.domain-overview { padding: 8px 0 24px; }
.domain-overview__header { display: flex; min-height: 112px; align-items: flex-start; gap: 12px; padding: 18px 4px 16px; border-bottom: 1px solid #e7ebf1; }
.domain-overview__identity { display: grid; min-width: 0; gap: 4px; }
.domain-overview__kicker { display: inline-flex; align-items: center; gap: 5px; color: #667085; font-size: 11px; }
.domain-overview__identity h2 { margin: 0; color: #1d2939; font-size: 20px; line-height: 28px; }
.domain-overview__path { overflow: hidden; color: #7a8495; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.domain-overview__identity p { max-width: 840px; margin: 5px 0 0; color: #667085; font-size: 12px; line-height: 1.6; }
.domain-overview__form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 16px 0 20px; border: 1px solid #e3e8f0; }
.domain-overview__form > div { min-height: 62px; padding: 12px 14px; border-right: 1px solid #e3e8f0; border-bottom: 1px solid #e3e8f0; }
.domain-overview__form > div:nth-child(2n) { border-right: 0; }
.domain-overview__form > div:nth-last-child(-n + 2) { border-bottom: 0; }
.domain-overview__form label { display: block; margin-bottom: 5px; color: #7a8495; font-size: 11px; }
.domain-overview__form strong { color: #344054; font-size: 13px; }
.domain-overview__status { margin-bottom: 20px; }
.domain-overview__status-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-top: 10px; }
.domain-overview__status-grid > div { min-height: 70px; padding: 12px; border: 1px solid #e3e8f0; border-radius: 5px; background: #fff; }
.domain-overview__status-grid strong, .domain-overview__status-grid small { display: block; }
.domain-overview__status-grid strong { margin-bottom: 5px; color: #344054; font-size: 12px; }
.domain-overview__status-grid small { color: #667085; font-size: 10px; line-height: 1.55; }
.domain-overview__body { display: grid; grid-template-columns: minmax(220px, 0.72fr) minmax(0, 1.28fr); gap: 24px; }
.domain-overview__body--single { grid-template-columns: minmax(0, 1fr); }
.domain-overview__section { min-width: 0; }
.domain-overview__section-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 38px; border-bottom: 1px solid #e7ebf1; }
.domain-overview__section-heading > div { display: inline-flex; align-items: center; gap: 7px; color: #526276; }
.domain-overview__section-heading strong { color: #344054; font-size: 13px; }
.domain-overview__section-heading span { color: #8a95a6; font-size: 10px; }
.domain-overview__rows { display: grid; }
.domain-overview__rows--bounded { max-height: min(360px, calc(100vh - 420px)); overflow: auto; padding-right: 4px; scrollbar-gutter: stable; }
.domain-overview__row { display: grid; grid-template-columns: 18px minmax(0, 1fr) 14px; align-items: center; gap: 8px; width: 100%; min-height: 54px; padding: 8px 4px; border: 0; border-bottom: 1px solid #edf0f4; background: transparent; color: #667085; cursor: pointer; text-align: left; }
.domain-overview__row:hover { background: #f7f9fc; }
.domain-overview__object-icon { color: #5072bb; }
.domain-overview__row-copy { display: grid; min-width: 0; gap: 3px; }
.domain-overview__row-copy strong, .domain-overview__row-copy small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.domain-overview__row-copy strong { color: #344054; font-size: 12px; }
.domain-overview__row-copy small { color: #8a95a6; font-size: 10px; }
@media (max-width: 1100px) {
  .domain-overview__body { grid-template-columns: 1fr; }
}
@media (max-width: 700px) {
  .domain-overview__form, .domain-overview__status-grid { grid-template-columns: 1fr; }
  .domain-overview__form > div,
  .domain-overview__form > div:nth-child(2n),
  .domain-overview__form > div:nth-last-child(-n + 2) { border-right: 0; border-bottom: 1px solid #e3e8f0; }
  .domain-overview__form > div:last-child { border-bottom: 0; }
}
.domain-overview .domain-overview__kicker,
.domain-overview .domain-overview__path,
.domain-overview .domain-overview__identity p,
.domain-overview .domain-overview__form label,
.domain-overview .domain-overview__status-grid small,
.domain-overview .domain-overview__section-heading span,
.domain-overview .domain-overview__row-copy small { font-size: 12px; }
.domain-overview .domain-overview__identity h2 { font-size: 18px; }
.domain-overview .domain-overview__form strong,
.domain-overview .domain-overview__section-heading strong,
.domain-overview .domain-overview__row-copy strong { font-size: 14px; }
</style>
