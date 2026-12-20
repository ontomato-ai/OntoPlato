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
code = code.replace(`'${marker}'`, () => JSON.stringify(css))
for (const name of cssFiles) fs.rmSync(path.join(dist, name))
fs.writeFileSync(jsFile, code)

const componentPath = path.join(here, 'component.mjs')
fs.writeFileSync(componentPath, code)
console.log(`component.mjs written (${code.length} bytes); styles inlined (${css.length} bytes)`)
