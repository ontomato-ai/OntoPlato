// Build the original sync Vue components into one domain-component ES module.
// Run `npm ci` in services/sync-engine/frontend (and once in this directory) first.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(here, '../../../..')
const syncFrontend = path.join(repoRoot, 'services/sync-engine/frontend')
const dist = path.join(here, 'dist')

// The original sync source resolves its dependencies from the sync frontend's
// node_modules. Expose the same install to this entry directory without
// committing anything (a symlink is enough on POSIX build hosts).
const modulesLink = path.join(here, 'node_modules')
if (!fs.existsSync(modulesLink)) {
  const target = path.join(syncFrontend, 'node_modules')
  if (!fs.existsSync(target)) {
    throw new Error(`Missing ${target}: run npm ci in services/sync-engine/frontend first`)
  }
  fs.symlinkSync(path.relative(here, target), modulesLink, 'dir')
}

// Imported only after the dependency symlink exists: ESM resolves static
// imports before any code in this file runs.
const { build } = await import('vite')
await build({ configFile: path.join(here, 'vite.config.mjs') })

const jsFile = path.join(dist, 'gewu-data-sync.mjs')
const cssFiles = fs.readdirSync(dist).filter(name => name.endsWith('.css'))
const css = cssFiles.map(name => fs.readFileSync(path.join(dist, name), 'utf8')).join('\n')
let code = fs.readFileSync(jsFile, 'utf8')
const marker = '__GEWU_SYNC_STYLES_PLACEHOLDER__'
if (!code.includes(marker)) throw new Error('style placeholder missing from the built module')
code = code.replace(new RegExp(`['"]${marker}['"]`), () => JSON.stringify(css))
if (code.includes(marker) || !css) throw new Error('sync component styles missing')
for (const name of cssFiles) fs.rmSync(path.join(dist, name))
fs.writeFileSync(jsFile, code)

if (process.argv.includes('--sdk')) {
  // The domain installer normally pairs the module with component.html.
  // For the SDK the same pair must be compiled as a Vue component.
  const out = path.join(repoRoot, 'packages/apps-sdk/src/generated')
  fs.mkdirSync(out, { recursive: true })
  const template = fs.readFileSync(path.join(here, 'component.html'), 'utf8')
  const module = code.replace(/from ["']@ontomato\/sdk\/panel["']/g, 'from "@ontomato/panel-runtime/core/member"')
  if (module === code || module.includes('@ontomato/sdk/panel')) throw new Error('Unexpected sync SDK dependencies')
  fs.writeFileSync(path.join(out, 'gewu-data-sync.js'), module)
  fs.writeFileSync(path.join(out, 'gewu-data-sync.d.ts'), [
    "import type { Component } from 'vue'",
    "declare const Sync: Component",
    "export default Sync",
    ...['GewuSyncApiSources', 'GewuSyncFlows', 'GewuSyncTools'].map(name => 'export declare const ' + name + ': Component'),
    '',
  ].join('\n'))
  fs.writeFileSync(path.join(out, 'GewuDataSync.vue'),
    `<script>\nimport sync from './gewu-data-sync.js'\nexport default { ...sync, inheritAttrs: false }\n</script>\n<template>\n${template}\n</template>\n`)
} else {
  fs.writeFileSync(path.join(here, 'component.mjs'), code)
}
console.log(`sync component written (${code.length} bytes); styles inlined (${css.length} bytes)`)
