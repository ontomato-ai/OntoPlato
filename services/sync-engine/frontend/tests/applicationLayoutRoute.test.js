import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const routerSource = readFileSync(new URL('../src/router/index.js', import.meta.url), 'utf8')
const layoutSource = readFileSync(new URL('../src/views/application/ApplicationLayout.vue', import.meta.url), 'utf8')

test('application routes render inside the pre-plugin application side navigation layout', () => {
  assert.match(routerSource, /ApplicationLayout\.vue/)
  assert.match(routerSource, /children:\s*applicationChildren/)
  assert.match(routerSource, /const applicationChildren = \[[\s\S]*name:\s*'project-application-release-detail'/)
  assert.match(routerSource, /const applicationChildren = \[[\s\S]*component:\s*\(\)\s*=>\s*import\('@\/views\/application\/ReleaseBatchDetail\.vue'\)/)
  assert.doesNotMatch(routerSource, /Overview\.vue|ChangeManagement\.vue/)
  assert.doesNotMatch(layoutSource, /project-application-overview|project-application-changes/)
})

test('release batch detail keeps the data sync menu item selected', () => {
  assert.match(layoutSource, /activeRouteGroups/)
  assert.match(layoutSource, /'project-application-releases':\s*\[\s*'project-application-releases',\s*'project-application-release-detail'\s*\]/)
  assert.match(layoutSource, /isNavActive\('project-application-releases'\)/)
})

test('application shell turns the fixed side navigation into a horizontal mobile rail', () => {
  assert.match(layoutSource, /@media\s*\(max-width:\s*680px\)[\s\S]*?\.layout-content\s*\{[\s\S]*?flex-direction:\s*column/)
  assert.match(layoutSource, /@media\s*\(max-width:\s*680px\)[\s\S]*?\.side-nav\s*\{[\s\S]*?width:\s*100%/)
  assert.match(layoutSource, /@media\s*\(max-width:\s*680px\)[\s\S]*?\.main-panel\s*\{[\s\S]*?width:\s*100%/)
})
