// Run after build.mjs --sdk. Exercise the real SDK module against isolated panel members.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const root = new URL('../../../../', import.meta.url)
const source = path => readFileSync(new URL(path, root), 'utf8')
const require = createRequire(new URL('services/sync-engine/frontend/package.json', root))
const { chromium } = require('playwright')
const browser = await chromium.launch({ executablePath: process.env.GEWU_TEST_BROWSER || undefined })
const page = await browser.newPage({ viewport: { width: 1139, height: 900 } })
const errors = []
page.on('pageerror', error => errors.push(error.message))
page.setDefaultTimeout(6500)

const member = `
import { ref } from "vue"
const scenario = location.search.slice(1)
const rows = scenario === "saved" ? [{id: 52, name: "订单库", target_type: "mysql"},
  {id: 29, name: "问数", target_type: "smart_qa"}] : []
const offer = (key, label) => ({ candidate_key: key.repeat(64), label, target_type: "postgresql", database: "sales", schema: "public" })
const items = scenario === "saved" ? [] : [offer("a", "主库")]
if (scenario === "multi") items.push(offer("b", "报表库"))
if (scenario === "bound") rows.push({ id: 72, target_type: "postgresql", name: "主库", last_test_status: "success",
  config: {platform_candidate_key: items[0].candidate_key} })
if (scenario.startsWith("native")) {
  items.length = 0
  rows.push({id: 83, name: "独立测试空间", target_type: "platform", last_test_status: "success", is_active: true,
    supports_data_sync: true, native_binding: scenario === "native" ? "verified" : "mismatch"})
}
window.actions = []
window.reads = []
export function useMember() {
  return { key: "sync", instance: usePanelContext().instance, data: { async read(name) {
    window.reads.push(name)
    const values = {
      syncContext: { projectId: 7 }, syncTargets: { items: [...rows] },
      platformTargets: { items, canManage: scenario !== "viewer" },
      syncModels: scenario === "native" ? [{ id: 54, name: "新项目" }] : [],
      syncReleaseCandidates: [{id: 27, version: "v1.1", status: "published", published_at: "2026-01-15"},
        {id: 26, version: "v1.0", status: "superseded", published_at: "2026-01-14"}],
      syncTargetPreflight: { status: "ready" }
    }
    if (!(name in values)) throw Error("Unexpected read: " + name)
    return { status:"ready", value:values[name] }
  } } }
}
export function useMemberParam() {
  const value = ref(null)
  return { value, set(v) { value.value = v; return true } }
}
export function useMemberOperation(name) {
  return { state:ref({ status:"ready" }), async run({request}) {
    window.actions.push({name,request})
    if (name !== "usePlatformTarget") throw Error(name)
    if (scenario === "cancel") return { decision:"cancel" }
    const key = request.query.candidate_key
    const selected = items.find(x => x.candidate_key === key)
    if (scenario !== "missing") rows.push({ id: 72, target_type:"postgresql", name:selected.label, last_test_status:"success",
      config: {platform_candidate_key:scenario === "changed" ? "c".repeat(64) : key, host:"db.example", database:"sales"} })
    return {decision:"confirm",response:{kind:"dispatched",outcome:{kind:"success",data:{
      candidate_key:key, id:72, last_test_status:"success", auto_created:true
    }}}}
  } }
}
export function usePanelContext() {
  return { instance: {
    operationIdOf(member, name) { return member + ':' + name },
    async writeOperation(id, invocation) {
      window.actions.push({ name: 'publishNativeSemantics', id, invocation })
      return { decision: 'confirm', response: { kind: 'dispatched', outcome: { kind: 'success', data: {} } } }
    },
  } }
}
`
const modules = {
  '/vue.js': readFileSync(require.resolve('vue/dist/vue.esm-browser.prod.js'), 'utf8'),
  '/sdk.js': source('packages/apps-sdk/src/generated/gewu-data-sync.js'),
  '/member.js': member,
}
const template = readFileSync(new URL('component.html', import.meta.url), 'utf8')
const html = `<!doctype html><meta charset="utf-8"><div id="app"></div>
<script type="importmap">{"imports":{"vue":"/vue.js","@ontomato/panel-runtime/core/member":"/member.js"}}</script>
<script type="module">import {createApp} from 'vue';import sdk from '/sdk.js'
createApp({...sdk,template:${JSON.stringify(template)}}).mount('#app')</script>`
await page.route('**/*', route => {
  const url = new URL(route.request().url())
  if (url.origin !== 'http://fixture.invalid' || route.request().method() !== 'GET') {
    errors.push('Unexpected network request: ' + url.pathname)
    return route.abort()
  }
  if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: html })
  if (modules[url.pathname]) return route.fulfill({ contentType: 'text/javascript', body: modules[url.pathname] })
  return route.fulfill({ status: 404 })
})
const button = name => page.getByRole('button', { name, exact: true })
const data = button('开始数据发布')
const semantic = button('发布到 OntoPlato')
const actions = () => page.evaluate(() => window.actions)
const snapshot = async name => {
  if (process.env.GEWU_TEST_ARTIFACTS) {
    const { join } = await import('node:path')
    await page.screenshot({ path: join(process.env.GEWU_TEST_ARTIFACTS, name + '.png') })
  }
}
try {
  for (const scenario of ['native', 'native-unbound', 'single', 'multi', 'cancel', 'viewer', 'missing', 'changed', 'bound', 'saved', 'semantic']) {
    await page.goto('http://fixture.invalid/?' + (scenario === 'semantic' ? 'saved' : scenario))
    await data.waitFor()
    assert.deepEqual(await actions(), [])
    assert.equal(await semantic.isEnabled(), true)
    if (scenario === 'semantic') {
      await semantic.click()
      await page.waitForFunction(() => window.actions.length === 1)
      assert.deepEqual((await actions())[0].invocation.call, { target: null, input: { project_id: 7 } })
      continue
    }
    if (scenario.startsWith('native')) {
      assert.equal(await data.isEnabled(), false)
      await page.locator('.v2-task-card--data .ant-select').click()
      const target = page.locator('.ant-select-item-option').filter({ hasText: '独立测试空间' })
      await target.waitFor()
      if (scenario !== 'native') {
        assert.match(await target.getAttribute('class'), /ant-select-item-option-disabled/)
        assert.deepEqual(await actions(), [])
        continue
      }
      await target.click()
      await data.click()
      await page.locator('.v2-target-card.selected').filter({ hasText: '隔离绑定已核验' }).waitFor()
      assert.equal(await button('下一步').isEnabled(), false)
      await page.locator('.v2-release-picker .ant-select').click()
      const versions = page.locator('.ant-select-dropdown:visible .ant-select-item-option')
      await versions.filter({ hasText: 'v1.1' }).waitFor()
      assert.equal(await versions.filter({ hasText: 'v1.0' }).count(), 0)
      await versions.filter({ hasText: 'v1.1' }).click()
      assert.equal(await button('下一步').isEnabled(), true)
      await page.locator('.ant-select-dropdown:visible').last().waitFor({ state: 'hidden' })
      await page.waitForFunction(() => !document.getAnimations().some(a => a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity))
      await snapshot('native-bind')
      assert.deepEqual(await actions(), [])
      continue
    }
    if (scenario === 'viewer') {
      assert.equal(await data.isEnabled(), false)
      await page.getByText(/请联系项目管理员绑定/).waitFor()
      continue
    }
    if (scenario === 'multi') {
      assert.equal(await data.isEnabled(), false)
      await page.locator('.v2-task-card--data .ant-select').click()
      const option = page.locator('.ant-select-item-option').filter({ hasText: '报表库' })
      await option.waitFor()
      await page.waitForFunction(() => {
        const el = document.querySelector('.ant-select-dropdown')
        return el && getComputedStyle(el).opacity === '1' && !el.getAnimations().length
      })
      await snapshot('platform-options')
      await option.click()
    }
    if (scenario === 'single') await snapshot('platform-default')
    await (scenario === 'semantic' ? semantic : data).click()
    if (scenario === 'cancel') {
      await page.waitForFunction(() => window.actions.length === 1)
      await data.waitFor()
      assert.equal(await page.locator('.v2-steps').count(), 0)
    } else if (scenario === 'missing' || scenario === 'changed') {
      await page.getByText(/未回读到已绑定/).waitFor()
      assert.equal(await page.locator('.v2-steps').count(), 0)
    } else {
      const selected = page.locator('.v2-target-card.selected')
      await selected.waitFor()
      assert.ok((await selected.innerText()).includes(({ multi: '报表库', saved: '订单库', semantic: '问数' })[scenario] || '主库'))
      if (scenario === 'multi') await snapshot('platform-wizard')
    }
    assert.deepEqual(await actions(), ['saved', 'semantic', 'bound'].includes(scenario) ? [] :
      [{ name: 'usePlatformTarget', request: { query: { candidate_key: (scenario === 'multi' ? 'b' : 'a').repeat(64) } } }])
  }
  assert.deepEqual(errors, [])
  console.log('SDK sync: 11 local browser scenarios passed; no network writes')
} catch (err) {
  console.error(errors, (await page.locator('body').innerText()).slice(0, 380))
  throw err
} finally {
  await browser.close()
}
