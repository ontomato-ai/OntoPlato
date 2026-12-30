import assert from 'node:assert/strict'

// Keep composition draft paths and field labels consistent across the frozen
// canvas components. Fail at build time if an upstream edit invalidates an anchor.
export function withCompositionPaths(name, source) {
  const edits = []
  function edit(anchor, value, side) {
    const at = source.indexOf(anchor)
    assert(at >= 0 && at === source.lastIndexOf(anchor), 'Ambiguous or missing canvas anchor in ' + name + ': ' + anchor.trim().slice(0, 80))
    const end = at + anchor.length
    edits.push({ start: side === 'after' ? end : at, end: side === 'before' ? at : end, value })
  }
  const before = (anchor, value) => edit(anchor, value, 'before')
  const after = (anchor, value) => edit(anchor, value, 'after')
  const replace = (anchor, value) => edit(anchor, value)

  if (name === 'manualCanvasData.js') {
    before(`export function tableKeyOf(datasourceId, tableName) {
`, `/** Resolve display text through the complete source identity, preserving physical keys. */
export function sourceFieldLabel(source, fieldIndex) {
  const sourceKey = source.key || fieldKeyOf(source.datasourceId, source.tableName, source.fieldName)
  const field = fieldIndex.get(sourceKey)?.field
  return text(field?.alias) || text(field?.comment) || text(field?.name) || text(source.fieldName)
}

`)
  }

  if (name === 'rowUnion.js') {
    replace(`        const path = { tableName: table.tableName, fieldName: field?.name, className: object.className, attributeName: attr.name, columnName }
`, `        const path = {
          key: field?.key,
          tableKey: table.key,
          datasourceId: table.datasourceId,
          tableName: table.tableName,
          fieldName: field?.name,
          branch,
          className: object.className,
          attributeName: attr.name,
          columnName,
        }
`)
  }

  if (name === 'canvasRules.js') {
    after(`  ok: { label: '已映射', color: '#10b981', soft: '#ecfdf5' },
`, `  dr: { label: '中间表草稿', color: '#7c3aed', soft: '#f5f3ff' },
`)
    replace(`  if (statuses.includes('ok') || context?.composition?.byField.has(fieldKey)) return 'ok'
  return rules.length && !active.length ? 'ig' : 'un'
`, `  if (statuses.includes('ok')) return 'ok'
  if (active.length) return 'un'
  if (rules.length) return 'ig'
  if (context?.composition?.byField.has(fieldKey)) return 'dr'
  return 'un'
`)
    replace(`  if (!rules.length) return (context?.attributeIndex?.get(attrKey)?.systemGeneratedIdentity || context?.composition?.byAttribute.has(attrKey)) ? 'ok' : 'un'
`, `  if (!rules.length) {
    if (context?.attributeIndex?.get(attrKey)?.systemGeneratedIdentity) return 'ok'
    if (context?.composition?.byAttribute.has(attrKey)) return 'dr'
    return 'un'
  }
`)
    replace(`  const stats = { ok: 0, un: 0, cf: 0, ig: 0, total: 0 }
`, `  const stats = { ok: 0, dr: 0, un: 0, cf: 0, ig: 0, total: 0 }
`)
    replace(`  const stats = { ok: 0, un: 0, cf: 0, total: 0 }
`, `  const stats = { ok: 0, dr: 0, un: 0, cf: 0, total: 0 }
`)
  }

  if (name === 'ProjectionCanvas.vue') {
    replace(`        <span class="mcv-fcard-meta">{{ fields.length }} 字段 · 已映射 {{ mappedCount }}</span>
`, `        <span class="mcv-fcard-meta">{{ fields.length }} 字段 · 已映射 {{ mappedCount }}<template v-if="draftCount"> · 中间表草稿 {{ draftCount }}</template></span>
`)
    replace(`        <a-tooltip v-for="item in fields" :key="item.key" :title="\`\${item.name}\${item.target ? \` → \${item.target}\` : '（未映射）'}\`" :trigger="['hover', 'focus']">
`, `        <a-tooltip v-for="item in fields" :key="item.key" :title="\`\${item.alias || item.name}\${item.name && item.alias && item.alias !== item.name ? \`（\${item.name}）\` : ''}\${item.target ? \` → \${item.target}\` : '（未映射）'}\`" :trigger="['hover', 'focus']">
`)
    after(`            >已忽略</span>
`, `            <span
              v-else-if="item.status === 'dr'"
              class="mcv-frow-target is-dr"
              :title="'中间表组合草稿路径，发布状态以发布记录为准'"
            >中间表草稿</span>
`)
    replace(`      <span class="mcv-proj-legend-row"><i class="is-ok" />已映射<i class="is-un" />未映射<i class="is-cf" />冲突</span>
`, `      <span class="mcv-proj-legend-row"><i class="is-ok" />已映射<i class="is-dr" />中间表草稿<i class="is-un" />未映射<i class="is-cf" />冲突</span>
`)
    replace(`const mappedCount = computed(() => (props.fields || []).filter(item => item.target).length)
`, `const mappedCount = computed(() => (props.fields || []).filter(item => item.status === 'ok' || item.status === 'cf').length)
const draftCount = computed(() => (props.fields || []).filter(item => item.status === 'dr').length)
`)
    replace(`const statusColor = item => (item.cf > 0 ? '#e11d48' : item.un > 0 ? '#b45309' : !item.ok ? '#cbd5e1' : '#10b981')
`, `const statusColor = item => (item.cf > 0 ? '#e11d48' : item.un > 0 ? '#b45309' : item.dr > 0 ? '#7c3aed' : !item.ok ? '#cbd5e1' : '#10b981')
`)
    replace(`  const filled = Boolean(item.ok || item.un || item.cf)
`, `  const filled = Boolean(item.ok || item.dr || item.un || item.cf)
`)
    after(`.mcv-proj-legend i.is-ok { background: #10b981; border-radius: 50%; }
`, `.mcv-proj-legend i.is-dr { background: #7c3aed; border-radius: 50%; }
`)
    after(`.mcv-frow.is-ok .mcv-frow-dot { background: #10b981; }
`, `.mcv-frow.is-dr .mcv-frow-dot { background: #7c3aed; }
`)
    after(`.mcv-frow-target.is-un { color: #b45309; }
`, `.mcv-frow-target.is-dr { color: #7c3aed; }
`)
  }

  if (name === 'CanvasInspector.vue') {
    replace(`          <span class="ci-mono">{{ kind === 'field' ? (field?.name || '字段') : (attribute?.name || '属性') }}</span>
`, `          <span class="ci-mono" :title="kind === 'field' ? (field?.name || '') : (attribute?.name || '')">{{ kind === 'field' ? (fieldLabel || field?.name || '字段') : (attribute?.alias || attribute?.name || '属性') }}</span>
`)
    replace(`            {{ field?.alias || field?.comment || '无中文名' }} · {{ baseType(field?.type) || '未知类型' }}
`, `            {{ field?.name && fieldLabel && fieldLabel !== field.name ? \`\${field.name} · \` : '' }}{{ baseType(field?.type) || '未知类型' }}
`)
    replace(`          <span class="ci-chip is-source">{{ field?.name || '—' }}</span>
`, `          <span class="ci-chip is-source" :title="field?.name || ''">{{ fieldLabel || field?.name || '—' }}</span>
`)
    before(`          <span v-else class="ci-chain-muted">{{ rule ? '直接写入，没有处理节点' : '还没有映射' }}</span>
`, `          <span v-else-if="!rule && compositionPaths.length" class="ci-chain-muted">通过中间表组合草稿投影，未确认发布状态</span>
`)
    before(`          <span v-else class="ci-chain-muted">未选择</span>
`, `          <template v-else-if="compositionTargets.length">
            <span
              v-for="target in compositionTargets"
              :key="target.attrKey"
              class="ci-chip is-target is-draft"
              :title="\`\${target.label} · 中间表组合草稿，发布状态以发布记录为准\`"
            >{{ target.label }}</span>
          </template>
`)
    after(`          <span v-else class="ci-chain-muted">未选择</span>
        </div>
      </div>
`, `      <div v-if="compositionPaths.length" class="ci-composition">
        <strong>中间表草稿路径</strong>
        <p>此处显示组合草稿中的字段投影。是否已发布请查看发布记录，是否已写入请查看同步结果。</p>
        <button
          v-for="path in compositionPaths"
          :key="\`\${path.tableKey}:\${path.branch}:\${path.columnName}:\${path.attrKey}\`"
          type="button"
          class="ci-composition-path"
          :title="\`\${path.tableName}.\${path.sourceLabel} → \${path.columnName} → \${path.targetLabel}\`"
          :disabled="!path.editable"
          @click="path.editable && emit('action', { type: 'edit-composition-path', path })"
        >{{ path.tableName }}.{{ path.sourceLabel }} → {{ path.columnName }} → {{ path.targetLabel }}</button>
      </div>
`)
    replace(`        <template v-if="draftDirty">改动已记到画布草稿，点「保存」才写入本体</template>
`, `        <template v-if="compositionPaths.length && !draftDirty">此字段有中间表草稿路径；发布与写入状态请查看对应记录</template>
        <template v-else-if="draftDirty">改动已记到画布草稿，点「保存」才写入本体</template>
`)
    after(`  field: { type: Object, default: null },
`, `  fieldLabel: { type: String, default: '' },
  mappingStatus: { type: String, default: '' },
  compositionPaths: { type: Array, default: () => [] },
`)
    after(`const draftDirty = computed(() => Boolean(props.ruleDirty || props.dirtyCount))
`, `const inspectorHasComposition = computed(() => props.kind === 'field' && props.compositionPaths.length > 0)
const compositionTargets = computed(() => {
  const seen = new Set()
  return props.compositionPaths
    .filter(path => {
      if (!path.attrKey || seen.has(path.attrKey)) return false
      seen.add(path.attrKey)
      return true
    })
    .map(path => ({ attrKey: path.attrKey, label: path.targetLabel }))
})
`)
    replace(`  if (!props.rule) return STATUS_META.un
`, `  const sharedStatus = STATUS_META[props.mappingStatus]
  if (sharedStatus) return sharedStatus
  if (!props.rule) return inspectorHasComposition.value ? STATUS_META.dr : STATUS_META.un
`)
    after(`.ci-chain { margin-top: 10px; display: grid; gap: 7px; padding: 9px 10px; border-radius: 8px; background: #f8fafc; border: 1px solid #eef2f7; }
`, `.ci-composition { display: grid; gap: 4px; margin-top: 8px; padding: 8px; border: 1px solid #ddd6fe; border-radius: 8px; background: #f5f3ff; color: #5b21b6; font-size: 12px; }
.ci-composition p { margin: 0; color: #6b7280; line-height: 1.45; }
.ci-composition-path { width: 100%; padding: 4px 6px; border: 1px solid #ddd6fe; border-radius: 5px; background: #fff; color: #5b21b6; text-align: left; font-size: 11px; overflow-wrap: anywhere; cursor: pointer; }
.ci-composition-path:hover:not(:disabled) { border-color: #a78bfa; background: #faf5ff; }
.ci-composition-path:disabled { color: #7c8798; cursor: default; }
`)
    after(`.ci-chip.is-target { background: #ecfdf5; color: #047857; }
`, `.ci-chip.is-target.is-draft { background: #f5f3ff; color: #6d28d9; border: 1px solid #ddd6fe; }
`)
  }

  if (name === 'ManualCanvasPage.vue') {
    after(`          <span class="mcv-stat is-ok">已映射 {{ overallStats.ok }}</span>
`, `          <a-tooltip v-if="overallStats.dr" title="此处统计画布草稿，不代表发布状态；正式同步使用已发布的映射">
            <span class="mcv-stat is-dr">中间表草稿 {{ overallStats.dr }}</span>
          </a-tooltip>
`)
    replace(`                    kind="mapping" :status="item.stats.cf ? 'conflict' : item.percent === 100 ? 'mapped' : ''"
                    :title="item.stats.cf ? \`\${item.stats.cf} 个字段有映射冲突：\${tableConflictText(item.table)}\` : (onlyUnresolved ? \`待定 \${item.unresolved} 个字段\` : \`已处理 \${item.stats.ok + item.stats.ig}/\${item.stats.total} 个字段\`)"
`, `                    kind="mapping" :status="item.stats.cf ? 'conflict' : item.percent === 100 ? (item.stats.ok + item.stats.ig === item.stats.total ? 'mapped' : 'draft') : ''"
                    :title="item.stats.cf ? \`\${item.stats.cf} 个字段有映射冲突：\${tableConflictText(item.table)}\` : (onlyUnresolved ? \`待定 \${item.unresolved} 个字段\` : \`已映射 \${item.stats.ok} · 中间表草稿 \${item.stats.dr} · 已忽略 \${item.stats.ig} · 未处理 \${item.stats.un}\`)"
`)
    replace(`                      <span class="mcv-qfield-name">{{ field.alias || field.comment || field.name }}</span>
                      <span v-if="(field.alias || field.comment) && (field.alias || field.comment) !== field.name" class="mcv-qfield-alias">{{ field.name }}</span>
`, `                      <span class="mcv-qfield-name">{{ sourceFieldLabel({ key: field.key, datasourceId: item.table.datasourceId, tableName: item.table.tableName, fieldName: field.name }, fieldIndex) || field.name }}</span>
                      <span class="mcv-qfield-alias">{{ field.name }}</span>
`)
    replace(`                  <span class="mcv-row-name">{{ field.name }}</span>
                  <span class="mcv-row-alias">{{ field.alias || field.comment || '' }}</span>
`, `                  <span class="mcv-row-name" :title="field.name">{{ sourceFieldLabel({ key: field.key, datasourceId: table.datasourceId, tableName: table.tableName, fieldName: field.name }, fieldIndex) || field.name }}</span>
                  <span class="mcv-row-alias" :title="field.name">{{ field.name }}</span>
`)
    replace(`                  <span
                    class="mcv-port is-right"
                    :class="\`is-\${fieldStatusOf(field.key)}\`"
                    :data-port="\`field:\${field.key}\`"
`, `                    <span
                      class="mcv-port is-right"
                      :class="\`is-\${fieldStatusOf(field.key)}\`"
                      :title="queueFieldMappingStatus[fieldStatusOf(field.key)]?.label || '未映射到本体属性'"
                      :aria-label="queueFieldMappingStatus[fieldStatusOf(field.key)]?.label || '未映射到本体属性'"
                      :data-port="\`field:\${field.key}\`"
`)
    before(`                  <a-tooltip title="只看还没有来源的属性">
`, `                  <span v-if="objectStatsOnCanvas(object).dr" class="mcv-mini-stat is-dr" :title="'中间表草稿路径尚未确认进入已发布映射'">中间表草稿 {{ objectStatsOnCanvas(object).dr }}</span>
`)
    before(`                      :data-port="\`attr:\${attribute.key}\`"
`, `                      :title="attributeStatusOf(attribute.key) === 'dr' ? '中间表草稿路径，尚未确认进入已发布映射' : attributeStatusOf(attribute.key) === 'ok' ? '已映射' : attributeStatusOf(attribute.key) === 'cf' ? '映射冲突' : '无来源'"
`)
    before(`              <span v-if="doneTables.has(activeTable.key)" class="mcv-ctx-done">已完成</span>
`, `              <span v-if="activeStats.dr" class="mcv-ctx-stat is-dr" :title="'中间表草稿路径不计入已映射；尚未确认进入已发布规则'">中间表草稿 {{ activeStats.dr }}</span>
`)
    after(`            :field="focusField"
`, `            :field-label="focusFieldLabel"
            :mapping-status="focusMappingStatus"
            :composition-paths="focusCompositionPaths"
`)
    before(`                      <span class="mcv-tattr-main">
`, `                      <i v-else-if="attributeStatusOf(attribute.key) === 'dr'" class="mcv-tattr-dot is-dr" :title="'中间表草稿路径，尚未确认进入已发布映射'"></i>
`)
    after(`  sampleValuesByField,
`, `  sourceFieldLabel,
`)
    replace(`      targets.push(\`\${path.className}.\${path.attributeName}（中间表草稿）\`)
`, `      const attribute = attributeIndex.value.get(attributeKeyOf(path.className, path.attributeName))
      targets.push(\`\${attribute?.classAlias || path.className}.\${attribute?.alias || path.attributeName}（中间表草稿）\`)
`)
    before(`    return {
      key: field.key,
`, `    const source = { key: field.key, datasourceId: table.datasourceId, tableName: table.tableName, fieldName: field.name }
`)
    replace(`      alias: field.alias || field.comment || field.name,
`, `      alias: sourceFieldLabel(source, fieldIndex.value) || field.alias || field.comment || field.name,
`)
    after(`      ok: stats.ok + stats.ig,
`, `      dr: stats.dr,
`)
    after(`      ok: stats.ok,
`, `      dr: stats.dr,
`)
    replace(`      isNew: sourceTables.size === 0 && stats.ok === 0 && stats.un === 0,
`, `      isNew: sourceTables.size === 0 && stats.ok === 0 && stats.dr === 0 && stats.un === 0,
`)
    before(`  un: { kind: '', label: '未映射到本体属性' },
`, `  dr: { kind: 'draft', label: '中间表草稿路径，发布状态以发布记录为准' },
`)
    replace(`  const stats = { ok: 0, un: 0, cf: 0, ig: 0 }
`, `  const stats = { ok: 0, dr: 0, un: 0, cf: 0, ig: 0 }
`)
    after(`    stats.ok += item.ok
`, `    stats.dr += item.dr
`)
    replace(`    : { ok: 0, un: 0, cf: 0, ig: 0, total: 0 }
`, `    : { ok: 0, dr: 0, un: 0, cf: 0, ig: 0, total: 0 }
`)
    replace(`    const handled = stats.ok + stats.ig
`, `    const handled = stats.ok + stats.dr + stats.ig
`)
    replace(`  if (!cls) return { ok: 0, un: 0, cf: 0, total: 0 }
  const stats = { ok: 0, un: 0, cf: 0, total: 0 }
`, `  if (!cls) return { ok: 0, dr: 0, un: 0, cf: 0, total: 0 }
  const stats = { ok: 0, dr: 0, un: 0, cf: 0, total: 0 }
`)
    replace(`      parts.push(\`\${sources.map(source => \`\${source.tableName}.\${source.fieldName}\`).join(' + ')} · \${label}\`)
`, `      parts.push(\`\${sources.map(source => \`\${source.tableName}.\${sourceLabel(source)}\`).join(' + ')} · \${label}\`)
`)
    after(`const focusIssues = computed(() => (focusRule.value ? ruleIssues(focusRule.value, context.value) : []))
`, `const focusCompositionPaths = computed(() => {
  if (!focusFieldKey.value) return []
  return (composition.value.byField.get(focusFieldKey.value) || []).map(path => {
    const attribute = attributeIndex.value.get(attributeKeyOf(path.className, path.attributeName))
    const sourceMatchesPlan = savedUnion.value?.target === path.className
      && savedUnion.value.sources?.[path.branch] === path.tableKey
    const column = sourceMatchesPlan
      ? savedUnion.value.columns.find(item => item.name === path.columnName)
      : null
    return {
      ...path,
      attrKey: attribute?.key || attributeKeyOf(path.className, path.attributeName),
      sourceLabel: sourceFieldLabel(path, fieldIndex.value) || path.fieldName || '固定值',
      targetLabel: \`\${attribute?.classAlias || path.className}.\${attribute?.alias || path.attributeName}\`,
      editable: Boolean(column && column.inputs?.[path.branch] === path.fieldName),
    }
  })
})
const focusFieldLabel = computed(() => {
  const field = focusField.value
  const table = field && fieldIndex.value.get(field.key)?.table
  if (!field || !table) return field?.alias || field?.comment || field?.name || ''
  return sourceFieldLabel({
    key: field.key,
    datasourceId: table.datasourceId,
    tableName: table.tableName,
    fieldName: field.name,
  }, fieldIndex.value) || field.name
})
const focusMappingStatus = computed(() => inspector.kind === 'field'
  ? fieldStatus(focusFieldKey.value, ruleIndex.value, context.value)
  : attributeStatus(focusAttrKey.value, ruleIndex.value, context.value))
`)
    before(`    case 'focus-field': {
`, `    case 'edit-composition-path': {
      const path = action.path || {}
      const edge = savedUnion.value?.target === path.className
        && savedUnion.value.sources?.[path.branch] === path.tableKey
        ? unionPaths.value.find(item => item.name === path.columnName && item.branch === path.branch)
        : null
      if (edge && !unionSaving.value) openCompositionEdge(edge)
      else message.info('这条路径不属于当前可编辑的中间表草稿')
      break
    }
`)
    replace(`  if (!rule) return composition.value.byAttribute.has(attrKey) ? '#0d9488' : '#b45309'
`, `  if (!rule) return composition.value.byAttribute.has(attrKey) ? '#7c3aed' : '#b45309'
`)
    before(`function attributeSourceText(attrKey) {
`, `function sourceLabel(source) {
  return sourceFieldLabel(source, fieldIndex.value)
}

`)
    replace(`    const labels = paths.map(path => \`\${path.tableName}.\${path.fieldName || '固定值'} → \${path.columnName}\`)
`, `    const labels = paths.map(path => \`\${path.tableName}.\${sourceLabel(path) || '固定值'} → \${path.columnName}\`)
`)
    replace(`    const sourceText = rule.sources.map(source => source.fieldName).join(' + ')
`, `    const sourceText = rule.sources.map(sourceLabel).join(' + ')
`)
    replace(`  const sourceText = first.sources.map(source => source.fieldName).join(' + ') || '无源字段'
`, `  const sourceText = first.sources.map(sourceLabel).join(' + ') || '无源字段'
`)
    after(`.mcv-stat.is-ok { color: #059669; }
`, `.mcv-stat.is-dr { color: #7c3aed; }
`)
    after(`.mcv-mini-stat.is-ok { color: #059669; }
`, `.mcv-mini-stat.is-dr { color: #7c3aed; }
`)
    before(`.mcv-port.is-un { border-color: #f59e0b; }
`, `.mcv-port.is-dr { border-color: #8b5cf6; background: #8b5cf6; }
`)
    after(`.mcv-tattr-dot.is-un { background: #f59e0b; }
`, `.mcv-tattr-dot.is-dr { background: #8b5cf6; }
`)
  }

  let boundary = source.length
  for (const { start, end, value } of edits.sort((a, b) => b.start - a.start)) {
    assert(end <= boundary, 'Overlapping composition edits in ' + name)
    source = source.slice(0, start) + value + source.slice(end)
    boundary = start
  }
  return source
}
