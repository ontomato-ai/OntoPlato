#!/usr/bin/env node
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import {
  firstMarkdownTitle,
  markdownRoutePath,
  rewriteExternalMarkdownLinks
} from '../docs/.vitepress/site-utils.mjs'

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const docsRoot = path.join(repositoryRoot, 'docs')
const manifestPath = path.join(docsRoot, 'site-versions.json')
const vitepressBin = path.join(docsRoot, 'node_modules', '.bin', 'vitepress')
const repositoryUrl = 'https://github.com/ontomato-ai/OntoPlato'

export function loadManifest(file = manifestPath) {
  return JSON.parse(fs.readFileSync(file, 'utf8'))
}

export function validateManifest(manifest) {
  if (!Array.isArray(manifest.versions) || manifest.versions.length === 0) {
    throw new Error('docs/site-versions.json must contain a non-empty versions array')
  }
  const paths = new Set()
  const branches = new Set()
  let latest = 0
  for (const version of manifest.versions) {
    for (const field of ['label', 'branch', 'path']) {
      if (!version[field] || typeof version[field] !== 'string') {
        throw new Error(`docs version is missing ${field}`)
      }
    }
    if (!version.path.startsWith('/') || !version.path.endsWith('/')) {
      throw new Error(`docs version ${version.label} path must start and end with /`)
    }
    if (paths.has(version.path)) throw new Error(`duplicate docs version path ${version.path}`)
    if (branches.has(version.branch)) throw new Error(`duplicate docs version branch ${version.branch}`)
    paths.add(version.path)
    branches.add(version.branch)
    if (version.latest) latest += 1
  }
  if (latest !== 1 || !manifest.versions.some((version) => version.latest && version.path === '/')) {
    throw new Error('exactly one latest docs version must be published at /')
  }
  return manifest
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    cwd: repositoryRoot,
    stdio: 'inherit',
    ...options
  })
  if (result.status !== 0) {
    throw new Error(`${command} ${args.join(' ')} failed with exit code ${result.status}`)
  }
}

function outputOf(command, args) {
  const result = spawnSync(command, args, {
    cwd: repositoryRoot,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe']
  })
  if (result.status !== 0) throw new Error(result.stderr.trim())
  return result.stdout.trim()
}

function shellQuote(value) {
  return `'${value.replaceAll("'", "'\\''")}'`
}

function copyDirectory(source, target, { merge = true, exclude = () => false } = {}) {
  if (!fs.existsSync(source)) return
  if (!merge) fs.rmSync(target, { recursive: true, force: true })
  fs.mkdirSync(target, { recursive: true })
  for (const entry of fs.readdirSync(source, { withFileTypes: true })) {
    if (exclude(entry.name, path.join(source, entry.name))) continue
    const sourcePath = path.join(source, entry.name)
    const targetPath = path.join(target, entry.name)
    if (entry.isDirectory()) copyDirectory(sourcePath, targetPath, { merge: true, exclude })
    else if (entry.isFile()) fs.copyFileSync(sourcePath, targetPath)
  }
}

function emptyDirectory(directory) {
  fs.rmSync(directory, { recursive: true, force: true })
  fs.mkdirSync(directory, { recursive: true })
}

export function resolveBranchCommit(branch) {
  const candidates = [`origin/${branch}`, branch]
  for (const ref of candidates) {
    const result = spawnSync('git', ['rev-parse', '--verify', `${ref}^{commit}`], {
      cwd: repositoryRoot,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore']
    })
    if (result.status === 0) return result.stdout.trim()
  }
  throw new Error(`cannot resolve docs branch ${branch}; fetch it before building`)
}

function exportBranch(version, temporaryRoot) {
  const commit = resolveBranchCommit(version.branch)
  if (!/^[0-9a-f]{40}$/.test(commit)) throw new Error(`unexpected commit for ${version.branch}: ${commit}`)
  const target = path.join(temporaryRoot, version.label.replace(/[^A-Za-z0-9.-]+/g, '-'))
  fs.mkdirSync(target, { recursive: true })
  run('sh', ['-c', `git archive ${commit} docs | tar -x -C ${shellQuote(target)}`])

  const targetDocs = path.join(target, 'docs')
  fs.rmSync(path.join(targetDocs, '.vitepress'), { recursive: true, force: true })
  copyDirectory(path.join(docsRoot, '.vitepress'), path.join(targetDocs, '.vitepress'), {
    exclude: (name) => name === 'cache' || name === 'dist'
  })
  fs.copyFileSync(manifestPath, path.join(targetDocs, 'site-versions.json'))
  fs.symlinkSync(path.join(docsRoot, 'node_modules'), path.join(targetDocs, 'node_modules'), 'dir')
  return { commit, targetDocs }
}

function listMarkdownFiles(directory, base = directory) {
  if (!fs.existsSync(directory)) return []
  const files = []
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const entryPath = path.join(directory, entry.name)
    if (entry.isDirectory()) files.push(...listMarkdownFiles(entryPath, base))
    else if (entry.isFile() && entry.name.endsWith('.md')) files.push(path.relative(base, entryPath))
  }
  return files.sort()
}

function urlJoin(base, target) {
  return `${base.endsWith('/') ? base : `${base}/`}${target}`
}

function githubFileUrl(commit, repositoryPath) {
  const encoded = repositoryPath.split('/').map(encodeURIComponent).join('/')
  return `${repositoryUrl}/blob/${commit}/${encoded}`
}

function generateAgentOutputs(sourceDocs, dist, version, commit) {
  const pages = []
  for (const locale of ['zh', 'en']) {
    const localeRoot = path.join(sourceDocs, locale)
    for (const relativePath of listMarkdownFiles(localeRoot, sourceDocs)) {
      const sourcePath = path.join(sourceDocs, relativePath)
      const markdown = fs.readFileSync(sourcePath, 'utf8')
      const rewritten = rewriteExternalMarkdownLinks(markdown, {
        sourcePath,
        docsRoot: sourceDocs,
        repositoryRef: commit,
        repositoryUrl
      })
      const outputPath = markdownRoutePath(relativePath)
      const outputFile = path.join(dist, outputPath)
      fs.mkdirSync(path.dirname(outputFile), { recursive: true })
      fs.writeFileSync(outputFile, rewritten)
      pages.push({
        locale,
        markdownPath: outputPath.split(path.sep).join('/'),
        title: firstMarkdownTitle(rewritten, outputPath),
        repositoryPath: `docs/${relativePath.split(path.sep).join('/')}`
      })
    }
  }

  copyDirectory(path.join(sourceDocs, 'assets'), path.join(dist, 'assets'))

  const linkLines = pages.map((page) => {
    const href = urlJoin(version.path, page.markdownPath)
    return `- [${page.title}](${href})`
  })
  const llms = [
    '# OntoPlato Documentation',
    '',
    `> OntoPlato documentation version ${version.label}. Markdown copies are provided for every page.`,
    '',
    ...linkLines,
    ''
  ].join('\n')
  fs.writeFileSync(path.join(dist, 'llms.txt'), llms)

  const full = [
    '# OntoPlato Documentation',
    '',
    `Version: ${version.label}`,
    '',
    ...pages.flatMap((page) => {
      const markdown = fs.readFileSync(path.join(dist, page.markdownPath), 'utf8')
      return [
        '',
        `<!-- source: ${githubFileUrl(commit, page.repositoryPath)} -->`,
        '',
        markdown.trimEnd(),
        ''
      ]
    })
  ].join('\n')
  fs.writeFileSync(path.join(dist, 'llms-full.txt'), full)
}

function buildFromSources(sourceDocs, dist, version, commit) {
  if (!fs.existsSync(vitepressBin)) {
    throw new Error('vitepress is not installed; run pnpm install first')
  }
  fs.rmSync(dist, { recursive: true, force: true })
  fs.mkdirSync(dist, { recursive: true })
  run(vitepressBin, ['build', sourceDocs], {
    env: {
      ...process.env,
      DOCS_BASE: version.path,
      DOCS_OUT_DIR: dist,
      DOCS_REPOSITORY_REF: commit,
      DOCS_REPOSITORY_URL: repositoryUrl,
      DOCS_VERSION_LABEL: version.label,
      DOCS_VERSIONS_JSON: JSON.stringify(validateManifest(loadManifest()).versions)
    }
  })
  generateAgentOutputs(sourceDocs, dist, version, commit)
}

function outputDirectoryFor(outputRoot, version) {
  return version.path === '/' ? outputRoot : path.join(outputRoot, version.path.replace(/^\/|\/$/g, ''))
}

function buildAll(outputRoot) {
  const manifest = validateManifest(loadManifest())
  emptyDirectory(outputRoot)
  fs.mkdirSync(path.join(repositoryRoot, '.build'), { recursive: true })
  const temporaryRoot = fs.mkdtempSync(path.join(repositoryRoot, '.build', 'docs-site-sources-'))
  const built = []
  try {
    for (const version of manifest.versions) {
      const { commit, targetDocs } = exportBranch(version, temporaryRoot)
      const stagingDist = path.join(targetDocs, '.build-dist')
      console.log(`Building documentation ${version.label} (${version.branch}, ${commit.slice(0, 12)}) at ${version.path}`)
      buildFromSources(targetDocs, stagingDist, version, commit)
      copyDirectory(stagingDist, outputDirectoryFor(outputRoot, version), { merge: true })
      built.push({ label: version.label, branch: version.branch, path: version.path, commit })
    }
  } finally {
    fs.rmSync(temporaryRoot, { recursive: true, force: true })
  }
  fs.writeFileSync(
    path.join(outputRoot, 'versions.json'),
    `${JSON.stringify({ versions: built }, null, 2)}\n`
  )
  console.log(`Documentation site written to ${outputRoot}`)
}

function buildCurrent(outputRoot) {
  const commit = outputOf('git', ['rev-parse', 'HEAD'])
  const version = { label: 'Local', path: '/' }
  emptyDirectory(outputRoot)
  console.log(`Building current documentation checkout at ${commit.slice(0, 12)}`)
  buildFromSources(docsRoot, outputRoot, version, commit)
  console.log(`Documentation site written to ${outputRoot}`)
}

const contentTypes = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.json': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.woff2': 'font/woff2'
}

function serveStatic(root, port) {
  const server = http.createServer((request, response) => {
    const url = new URL(request.url || '/', 'http://127.0.0.1')
    let pathname
    try {
      pathname = decodeURIComponent(url.pathname)
    } catch {
      response.writeHead(400)
      response.end('bad request')
      return
    }
    const candidates = []
    if (pathname.endsWith('/')) candidates.push(`${pathname}index.html`)
    else {
      candidates.push(pathname)
      if (!path.extname(pathname)) candidates.push(`${pathname}.html`, `${pathname}/index.html`)
    }

    for (const candidate of candidates) {
      const file = path.normalize(path.join(root, candidate))
      if (!(file === root || file.startsWith(`${root}${path.sep}`)) || !fs.existsSync(file) || !fs.statSync(file).isFile()) continue
      response.writeHead(200, { 'content-type': contentTypes[path.extname(file)] || 'application/octet-stream' })
      fs.createReadStream(file).pipe(response)
      return
    }
    response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' })
    response.end('not found')
  })
  server.listen(port, '127.0.0.1', () => {
    console.log(`Documentation preview: http://127.0.0.1:${port}/`)
  })
}

function usage() {
  console.error(`Usage:
  node scripts/docs-site.mjs build --current [--out <directory>]
  node scripts/docs-site.mjs build --all [--out <directory>]
  node scripts/docs-site.mjs preview [--dir <directory>] [--port <port>]`)
  process.exit(1)
}

function main(argv) {
  const [command, ...args] = argv
  const valueAfter = (name, fallback) => {
    const index = args.indexOf(name)
    return index >= 0 ? args[index + 1] : fallback
  }
  if (command === 'build') {
    const out = path.resolve(repositoryRoot, valueAfter('--out', args.includes('--all') ? '.build/docs-site' : '.build/docs-site-current'))
    if (args.includes('--all')) buildAll(out)
    else if (args.includes('--current')) buildCurrent(out)
    else usage()
    return
  }
  if (command === 'preview') {
    const directory = path.resolve(repositoryRoot, valueAfter('--dir', '.build/docs-site'))
    const port = Number(valueAfter('--port', process.env.PORT || '4173'))
    if (!fs.existsSync(path.join(directory, 'versions.json'))) buildAll(directory)
    serveStatic(directory, port)
    return
  }
  usage()
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2))
}
