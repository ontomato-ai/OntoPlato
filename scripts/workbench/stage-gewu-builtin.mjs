// Stage the optional product separately. Do not install half of a product into the default catalog.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { existsSync, readFileSync, readdirSync, mkdirSync, writeFileSync } from 'node:fs'
import { resolve, join, dirname } from 'node:path'
import { createRequire } from 'node:module'
import { REPO_ROOT, generatePresetAgentsCatalog } from './generate-preset-agents-catalog.mjs'
import { builtinApplicationSchema } from '../../packages/contracts/src/platform-identity.ts'
import { builtinProductPanelInputSchema, builtinProductProjectionInputSchema } from '../../packages/contracts/src/product-panels.ts'
import { panelModuleImports } from '../../packages/contracts/src/panel-module.ts'
import { platformSkillRef } from '../../packages/contracts/src/agent-runtime-skills.ts'
import { builtinProductCatalogSchema, extractPanelReferenceEdges, extractProjectionReferenceEdges } from '../../packages/contracts/src/product-reference-edges.ts'
import { checkProjectionComponentCompatibility } from '../../packages/workbench-server/src/services/product-panels/component-wiring.ts'
import { parseSkillPackage, readSkillPackage } from '../../packages/workbench-server/src/core/skills/package.ts'
import { overrideContentPaths, skillsRootForLocale } from '../../packages/workbench-server/src/content/layout.ts'
import { defaultSystemPrompt } from '../../packages/workbench-server/src/services/assistant/prompts.ts'
import { parseSkillMarkdownFrontmatter } from '../../packages/workbench-server/src/core/skills/manifest.ts'
import { GEWU_ENTRY, GEWU_KIND, modelingCapabilities } from '../../packages/workbench-server/src/services/gewu/definition.ts'
import { GEWU_SKILLS } from '../../packages/workbench-server/src/services/gewu/agent.ts'

const [componentFile, backend, output, resourcesMode] = process.argv.slice(2)
assert(output && backend && componentFile, 'Expected component.json, source backend directory and a fresh staging directory')
const root = resolve(REPO_ROOT, 'applications/data-governance')
const yaml = createRequire(resolve(REPO_ROOT, 'packages/workbench-server/package.json'))('yaml')
const text = file => readFileSync(file, 'utf8').replace(/^\uFEFF/, '')
const json = file => JSON.parse(text(file))
const sha = data => createHash('sha256').update(data).digest('hex')
const files = new Map()
const stage = (name, value) => files.set(name, typeof value === 'string' ? value : JSON.stringify(value, null, 2) + '\n')
const { applicationId, useId, panelId } = GEWU_ENTRY
const projectionId = 'builtin-product-gewu-modeling-session'
const componentId = '@ontomato/sdk:GewuModeling'
const component = json(componentFile)
const { revision, ...source } = json(join(root, 'projections/gewu-modeling-session.json'))
assert.deepEqual(component.declaration, json(join(root, 'component-package/modeling/declaration.json')))
assert.equal(source.componentId, component.declaration.componentId)
// Platform registrations cannot embed domain object identities, even for the domain singleton.
const adapter = { kind: 'object', objectType: 'platform:DataAdapterConfig' }
for (const binding of [source.data.sourceConfig.source.object, source.data.sourceRecord.source.object, source.operations.saveSource.target]) {
  assert.deepEqual(binding, { literal: { className: adapter.objectType, primaryKey: 'domain' } })
  delete binding.literal
  binding.input = 'adapterTarget'
}
source.inputs.adapterTarget = adapter
// The working copy and AgentSession own this view; platform schema editors are separate products.
source.data.modelingDraft = { source: { object: { input: 'sessionTarget' } }, read: 'modelingDraft', params: {} }
const data = { ...component.declaration.data, modelingDraft: { results: ['platform:AgentSession/ModelingDraft'], required: true } }
for (const key of ['nodes', 'edges', 'attributes', ...Object.keys(data).filter(k => /^(new|edit)(ObjectType|Relationship|Attribute)Form$/.test(k))]) {
  delete source.data[key]
  delete data[key]
}
for (const key of Object.keys(source.operations)) {
  if (/^(new|edit|delete)(ObjectType|Relationship|Attribute)$/.test(key)) delete source.operations[key]
}
for (const key of ['nodeTarget','attrTarget','edgeTarget']) delete source.inputs[key]
for (const key of ['selectedNode','selectedEdge']) delete source.outputs[key]
const projection = builtinProductProjectionInputSchema.parse({ ...source, componentId, visibility: 'platform' })
const declaration = { ...component.declaration, data, componentId, inputs: projection.inputs, outputs: projection.outputs }
assert.equal(checkProjectionComponentCompatibility(projection, declaration), null)
const mod = component.source.module
assert(!/\/api\/|\/apps\/|datagov-session|domain-component:|data_agent_(?:token|apikey)|XMLHttpRequest|fetch\s*\(/.test(mod))
assert.equal(component.source.template, '<component :is="\'style\'" v-text="originalStyles" /><Original />')
stage('sdk/original.mjs', mod)
stage('sdk/GewuModeling.mjs', `import { h } from 'vue'
import original from './original.mjs'
export const GewuModeling = { ...original, render() {
  return [h('style', this.originalStyles), h(original.components.Original)]
} }
`)
stage('sdk/declaration.json', declaration)

const bind = entries => Object.fromEntries(Object.keys(entries).map(key => [key, { state: key }]))
const state = Object.fromEntries(Object.entries({ ...projection.inputs, ...projection.outputs }).map(([key, type]) => [key, { type }]))
const panelModule = text(join(root, 'component-package/modeling/builtin/panel.mjs'))
await panelModuleImports(panelModule)
const panel = builtinProductPanelInputSchema.parse({
  name: projection.name, description: projection.description, visibility: 'platform',
  manifest: { state, members: { modeling: {
    target: { projectionId }, inputs: bind(projection.inputs), outputs: bind(projection.outputs),
    readOperationInputs: { testSource: { draft: { slot: 'modeling' }, parameters: { fields: {} } } },
  } } },
  content: { html: '<projection slot="modeling" />', module: panelModule },
})
stage('products.json', builtinProductCatalogSchema.parse({ schemaVersion: 2, items: [
  { kind: 'COMPONENT', id: componentId, name: 'GewuModeling', references: [] },
  { kind: 'PANEL', id: panelId, name: panel.name, template: false, definition: panel, references: extractPanelReferenceEdges(panel) },
  { kind: 'PROJECTION', id: projectionId, name: projection.name, definition: projection, references: extractProjectionReferenceEdges(projection) },
] }))
const names = { en: 'Gewu', 'zh-CN': '格物' }
const descriptions = { en: 'Ontology modeling from connected data sources', 'zh-CN': projection.description }
const path = '/' + applicationId
stage('applications/gewu.json', builtinApplicationSchema.parse({
  id: applicationId, kind: 'native', rail: 'shortcuts', category: 'business', sort: 100,
  entry: { path, renderer: 'panels', entryKey: useId, home: path }, scheduleAdapter: null,
  allowStandalone: true, framePanelId: 'builtin-product-platform-frame',
  declaration: { names, descriptions, icon: 'ontology', groups: [], includePlatformAgentsInChat: false,
    panelUses: [{ id: useId, panelId, path, names, descriptions, pageKey: useId,
      defaultAgent: { kind: 'preset', agentKind: GEWU_KIND } }] },
}))
const presets = (await generatePresetAgentsCatalog(REPO_ROOT)).presets.filter(a => a.kind === GEWU_KIND)
assert.equal(presets.length, 1)
stage('preset-agents.json', { schemaVersion: 1, presets })
stage('operations.json', modelingCapabilities)

const prompt = key => parseSkillMarkdownFrontmatter(text(join(backend, 'prompt_assets/ai-workbench-runtime', key + '.md'))).content
const sourcePrompt = ['system_parts/core', 'system_parts/communication',
  'system_parts/skill_protocol', 'domains/ontology_modeling'].map(prompt).join('\n\n')
const protocol = [
  '当前运行环境：OntoPlato 格物独立隔离项目。下面是工具调用协议，不改变原技能的建模判断标准。',
  '通过 gewu-ontology-modeling 技能目录下 node scripts/modeling.mjs 调用本轮工具，标准输入为单个 JSON 对象。',
  '先读 {"operation":"modeling_context"} 获取本轮项目、数据源、字段、scope_hash 与 revision；不得使用历史项目或猜测标识。',
  '回读 {"operation":"read_session_draft"}；用户要求建模且范围和身份键明确时，按原技能的直映条件分批直接执行',
  '{"operation":"generate_session_draft","datasource_id":整数,"table_names":["实际表名"],"scope_hash":"本轮范围哈希","expected_revision":读取的修订号,"decision":"core_object 或 event_or_fact_object","reason":"基于来源证据的实际业务边界理由"}。',
  '同一批只能包含边界判断与业务理由相同的表。需要合并、拆分或判断不清时不得强行一表一对象。',
  '每批按返回 revision 续写；冲突时先回读，不能强制覆盖。用 {"operation":"preview_session_draft"} 编译检查。',
  '仅处理授权的会话草稿，不提交正式变更。工具未返回成功不得声称完成。仅有实际阻碍决策时询问用户；不得增加逐批采纳或审阅步骤。',
  '未提供正式写入、发布、回滚或跨项目操作，不能调用其他渠道替代。'
].join('\n')
stage('prompts/assistant/' + GEWU_KIND + '/system.md', sourcePrompt + '\n\n' + protocol + '\n')
const sourceSkillName = skill => skill.replace(/^gewu-/, '')
const remapSkillReferences = value => GEWU_SKILLS
  .map(name => [sourceSkillName(name), name])
  .sort(([a], [b]) => b.length - a.length)
  .reduce((result, [sourceName, packageName]) => result.replaceAll(sourceName, packageName), value)
for (const skill of GEWU_SKILLS) {
  const sourceName = sourceSkillName(skill)
  assert.notEqual(sourceName, skill, 'Gewu skill packages must have private platform names')
  const folder = join(backend, 'skills', sourceName)
  const { frontmatter, content } = parseSkillMarkdownFrontmatter(text(join(folder, 'SKILL.md')))
  const { name, description, compatibility, metadata, ...originalFields } = frontmatter
  assert.equal(name, sourceName)
  const markdown = '---\n' + yaml.stringify({
    name: skill, description: remapSkillReferences(description), compatibility,
    metadata: { ...metadata, 'data-gov/source-name': sourceName,
      'data-gov/source-fields': JSON.stringify(originalFields) },
  }) + '---\n' + remapSkillReferences(content)
  const resources = { 'SKILL.md': markdown, 'ontoplato.json': JSON.stringify({ selectionScope: 'system-only' }) }
  if (skill === 'gewu-ontology-modeling')
    resources['scripts/modeling.mjs'] = text(join(root, 'component-package/modeling/builtin/modeling-tool.mjs'))
  for (const entry of readdirSync(folder, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue
    const full = join(entry.parentPath, entry.name)
    const relative = full.slice(folder.length + 1).replaceAll('\\', '/')
    if (/^(references|templates)\/.+\.(md|json|yaml)$/.test(relative) || relative === '.data-gov/manifest.yaml') {
      let resource = text(full)
      if (relative.endsWith('.md')) resource = remapSkillReferences(resource)
      if (relative === '.data-gov/manifest.yaml') {
        const manifest = yaml.parse(resource)
        assert.equal(manifest.name, sourceName)
        manifest.name = skill
        resource = yaml.stringify(manifest)
      }
      resources[relative] = resource
    }
  }
  assert(resources['.data-gov/manifest.yaml'], 'Missing skill manifest: ' + skill)
  if (skill === 'gewu-ontology-modeling') {
    const roles = yaml.parse(resources['.data-gov/manifest.yaml']).subagents
    assert.deepEqual(roles.map(role => role.name), ['ontology_researcher', 'ontology_reviewer', 'ontology_drafter'])
    for (const role of roles) {
      assert(role.system_prompt?.trim())
      resources['references/roles/' + role.name + '.md'] = remapSkillReferences(role.system_prompt)
    }
  }
  assert.equal(parseSkillMarkdownFrontmatter(markdown).content, remapSkillReferences(content))
  parseSkillPackage(Object.entries(resources).map(([path, data]) =>
    ({ path, content: Buffer.from(data).toString('base64') })), platformSkillRef(skill))
  for (const locale of ['zh', 'en'])
    for (const [path, data] of Object.entries(resources)) stage('skills/' + locale + '/' + skill + '/' + path, data)
}
mkdirSync(output)
for (const [path, data] of files) {
  const file = join(output, path)
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, data, { flag: 'wx' })
}
// Exercise the actual workbench loaders in a fresh runtime, not the shared deployment.
const runtime = resolve(output, 'runtime')
overrideContentPaths({ runtimeRoot: runtime, skillsRoot: resolve(output, 'skills'),
  prompts: [{ from: resolve(output, 'prompts'), to: '.' }] })
try {
  assert.equal(defaultSystemPrompt(GEWU_KIND, 'zh-CN')?.trim(), (sourcePrompt + '\n\n' + protocol).trim())
  for (const locale of ['zh-CN', 'en']) for (const skill of GEWU_SKILLS) {
    const pkg = await readSkillPackage(join(skillsRootForLocale(locale), skill), platformSkillRef(skill))
    if (skill === 'gewu-ontology-modeling') assert(pkg.files.some(f => f.path === 'scripts/modeling.mjs'))
  }
} finally {
  overrideContentPaths(null)
}
// Only copy validated system resources. Never install the staged application or overwrite local edits.
if (resourcesMode) {
  assert(['--install-agent', '--check-agent'].includes(resourcesMode))
  for (const [path, data] of files) {
    if (!/^(skills|prompts)\//.test(path)) continue
    const file = join(REPO_ROOT, path.startsWith('skills/') ? '' : 'packages/workbench-server', path)
    if (resourcesMode === '--install-agent' && !existsSync(file)) {
      mkdirSync(dirname(file), { recursive: true })
      writeFileSync(file, data, { flag: 'wx' })
    }
    assert.equal(sha(text(file).replaceAll('\r\n','\n')), sha(data.replaceAll('\r\n','\n')), path)
  }
}
const summary = { applicationId, componentId, projectionId, panelId, agent: GEWU_KIND, skills: GEWU_SKILLS,
  verifiedByRuntimeLoaders: true, sourcePromptSha256: sha(sourcePrompt), protocolSha256: sha(protocol),
  capabilities: modelingCapabilities, resourceMode: resourcesMode ?? 'stage-only',
  installedAgentResources: resourcesMode === '--install-agent',
  files: Object.fromEntries([...files].map(([key, data]) => [key, sha(data)])) }
writeFileSync(join(output, 'manifest.json'), JSON.stringify(summary, null, 2), { flag: 'wx' })
console.log('Validated and staged', files.size, 'files in', output)
