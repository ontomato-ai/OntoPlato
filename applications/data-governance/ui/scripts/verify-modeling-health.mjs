// Run from frontend: node scripts/verify-modeling-health.mjs. Uses only an in-memory report.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { chromium } from 'playwright'
import vue from '@vitejs/plugin-vue'
import { createServer } from 'vite'

const fixture = `
import { createApp, h } from 'vue'
import Panel from '/src/views/project-workbench/WorkbenchModelingReportPanel.vue'
import { buildWorkbenchModelingReportPanelData as build } from '/src/views/project-workbench/workbenchModelingReportBuilder.js'
import { installI18n } from '/src/i18n/index.js'
const report = build({currentModelingReport: {
  summary: {class_count:3, relationship_count:3}, health_score:67,
  semantic_assessment:{contract:'semantic-health/v1', scores:{}, score:null, question_checked:0, question_answerable:0},
  relationship_execution:{blocked:3}}, businessQuestionStats:{total:2}, governanceTodoLoaded:true})
const app = createApp({render:()=>h(Panel,{report})}); installI18n(app)
app.component('a-button',{render(){return h('button',this.$slots.default?.())}}); app.mount('#app')`
const server = await createServer({ configFile:false, resolve:{alias:{'@':resolve('src')}}, plugins:[vue(), {
  name:'health-fixture', configureServer(server) {
    server.middlewares.use('/__fixture', (_req,res) => {res.setHeader('content-type','text/html; charset=utf-8'); res.end('<!DOCTYPE html><meta charset=utf-8><div id="app"></div><script type="module" src="/fixture.js"></script>')})
  }, resolveId:id=>id==='/fixture.js'?id:null, load:id=>id==='/fixture.js'?fixture:null,
}], optimizeDeps:{include:['vue']}, server:{host:'127.0.0.1',port:5197}, logLevel:'error' })
let browser
try {
  await server.listen()
  browser = await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH, headless:true})
  const page = await browser.newPage({viewport:{width:1230,height:750}})
  const errors = []; page.on('pageerror', e=>errors.push(e.message))
  await page.goto(server.resolvedUrls.local[0]+'__fixture')
  assert.equal(await page.locator('.health-score-value').innerText(),'—')
  assert.match(await page.locator('.report-readiness').innerText(),/物化阻断 3 条/)
  assert.equal(await page.locator('.health-radar-svg').count(),0)
  await mkdir('output/playwright',{recursive:true}); await page.screenshot({path:'output/playwright/model-health-blocked.png'})
  await page.getByRole('button',{name:'问答支撑',exact:true}).click()
  assert.match(await page.locator('.report-detail-pane:visible').innerText(),/未验证/)
  assert.equal(await page.locator('.question-counts:visible').count(),0)
  assert.deepEqual(errors,[])
  console.log('PASS: report overview and question details rendered as expected')
} finally {
  await browser?.close(); await server.close()
}
