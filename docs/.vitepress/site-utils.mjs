import path from 'node:path'

function splitHref(href) {
  const match = href.match(/^([^#?]*)((?:\?[^#]*)?(?:#.*)?)$/)
  return {
    pathname: match?.[1] ?? href,
    suffix: match?.[2] ?? ''
  }
}

function isOutsideRelative(relativePath) {
  return relativePath === '..' || relativePath.startsWith(`..${path.sep}`)
}

export function rewriteLinkTarget(href, { sourcePath, docsRoot, repositoryRef, repositoryUrl }) {
  if (
    !href ||
    href.startsWith('#') ||
    href.startsWith('//') ||
    /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(href)
  ) {
    return href
  }

  const { pathname, suffix } = splitHref(href)
  if (!pathname || pathname.startsWith('/')) return href

  let decodedPathname
  try {
    decodedPathname = decodeURIComponent(pathname)
  } catch {
    return href
  }

  const resolved = path.resolve(path.dirname(sourcePath), decodedPathname)
  const relativeToDocs = path.relative(docsRoot, resolved)
  if (!isOutsideRelative(relativeToDocs)) return href

  const repositoryRoot = path.dirname(docsRoot)
  const relativeToRepository = path.relative(repositoryRoot, resolved)
  if (!relativeToRepository || isOutsideRelative(relativeToRepository) || path.isAbsolute(relativeToRepository)) {
    return href
  }

  const encodedPath = relativeToRepository
    .split(path.sep)
    .map((segment) => encodeURIComponent(segment))
    .join('/')
  const encodedRef = encodeURIComponent(repositoryRef)
  const kind = path.extname(decodedPathname) ? 'blob' : 'tree'
  return `${repositoryUrl}/${kind}/${encodedRef}/${encodedPath}${suffix}`
}

function rewriteMarkdownLinkLine(line, options) {
  const rewriteTarget = (target) => rewriteLinkTarget(target, options)
  const rewriteInline = (text) =>
    text
      .replace(/(!?)\[([^\]\n]*)\]\(<([^>\s]+)>((?:\s+[^)]*)?)\)/g, (whole, bang, label, target, rest) => {
        const rewritten = rewriteTarget(target)
        return rewritten === target ? whole : `${bang}[${label}](<${rewritten}>${rest})`
      })
      .replace(/(!?)\[([^\]\n]*)\]\(([^)\s]+)((?:\s+[^)]*)?)\)/g, (whole, bang, label, target, rest) => {
        const rewritten = rewriteTarget(target)
        return rewritten === target ? whole : `${bang}[${label}](${rewritten}${rest})`
      })

  const reference = line.match(/^(\s{0,3}\[[^\]]+\]:\s*)(<([^>\s]+)>|(\S+))(\s.*)?$/)
  if (reference) {
    const target = reference[3] || reference[4]
    const rewritten = rewriteTarget(target)
    if (rewritten !== target) {
      const brackets = reference[3] ? '<>' : ''
      return `${reference[1]}${brackets[0] || ''}${rewritten}${brackets[1] || ''}${reference[5] || ''}`
    }
  }

  let output = ''
  let cursor = 0
  while (cursor < line.length) {
    const remainder = line.slice(cursor)
    const code = remainder.match(/(`+)(.*?)\1/)
    if (!code) {
      output += rewriteInline(remainder)
      break
    }
    const start = cursor + code.index
    output += rewriteInline(line.slice(cursor, start))
    output += code[0]
    cursor = start + code[0].length
  }
  return output || rewriteInline(line)
}

export function rewriteExternalMarkdownLinks(markdown, options) {
  const lines = markdown.split(/(\r?\n)/)
  let fenceMarker = null

  for (let index = 0; index < lines.length; index += 2) {
    const line = lines[index]
    const fence = line.match(/^\s*(```+|~~~+)/)
    if (fence) {
      const marker = fence[1][0]
      if (!fenceMarker) fenceMarker = marker
      else if (marker === fenceMarker) fenceMarker = null
      continue
    }
    if (fenceMarker) continue

    lines[index] = rewriteMarkdownLinkLine(line, options)
  }

  return lines.join('')
}

export function externalLinksMarkdownItPlugin(md, options) {
  md.core.ruler.push('ontoplato-external-docs-links', (state) => {
    const sourcePath = state.env.realPath || state.env.path || path.join(options.docsRoot, state.env.relativePath || '')
    if (!sourcePath) return

    for (const token of state.tokens) {
      if (token.type !== 'inline' || !token.children) continue
      for (const child of token.children) {
        if (child.type !== 'link_open') continue
        const href = child.attrGet('href')
        const rewritten = rewriteLinkTarget(href, { ...options, sourcePath })
        if (rewritten !== href) child.attrSet('href', rewritten)
      }
    }
  })
}

export function firstMarkdownTitle(markdown, fallback) {
  const title = markdown.match(/^#\s+(.+)$/m)?.[1]?.trim()
  return title || fallback
}

export function markdownRoutePath(relativePath) {
  const normalized = relativePath.split(path.sep).join('/')
  const withoutLocale = normalized.startsWith('zh/') ? normalized.slice(3) : normalized
  if (withoutLocale === 'README.md') return 'index.md'
  if (withoutLocale.endsWith('/README.md')) return `${withoutLocale.slice(0, -'README.md'.length)}index.md`
  return withoutLocale
}
