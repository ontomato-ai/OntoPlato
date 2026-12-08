import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'
import { createHash } from 'node:crypto'
import { ontoplatoAccentPlugin } from './ontoplatoAccent.mjs'

export function resolveManualChunk(id) {
  if (id.includes('\0vite/preload-helper')) {
    return 'runtime-preload'
  }
  if (!id.includes('node_modules')) return undefined
  // Ant Design Vue imports Vue runtime helpers. Keeping them in separate
  // manual chunks creates a vendor-vue <-> vendor-antd initialization cycle
  // and can trigger a TDZ error before the app starts.
  if (
    id.includes('/vue/') ||
    id.includes('/vue-router/') ||
    id.includes('/pinia/') ||
    id.includes('/ant-design-vue/') ||
    id.includes('/@ant-design/')
  ) {
    return 'vendor-ui'
  }
  if (id.includes('/monaco-editor/')) {
    return 'vendor-monaco'
  }
  if (id.includes('/@antv/') || id.includes('/cytoscape') || id.includes('/dagre/') || id.includes('/elkjs/')) {
    return 'vendor-graph'
  }
  if (id.includes('/mermaid/') || id.includes('/marked') || id.includes('/highlight.js/') || id.includes('/katex/')) {
    return 'vendor-markdown'
  }
  if (id.includes('/three/') || id.includes('/d3') || id.includes('/force-graph/')) {
    return 'vendor-visual'
  }
  return undefined
}

export function resolveEntryFileName(chunkInfo) {
  return 'assets/[name]-[hash].js'
}

export function frontendBuildIdentityPlugin(base = '/') {
  const prefix = base.endsWith('/') ? base : `${base}/`
  return {
    name: 'frontend-build-identity',
    enforce: 'post',
    generateBundle(_options, bundle) {
      const hash = createHash('sha256')
      for (const key of Object.keys(bundle).sort()) {
        const item = bundle[key]
        hash.update(key)
        hash.update(item.type === 'chunk' ? item.code : String(item.source))
      }
      const buildId = hash.digest('hex').slice(0, 20)
      const entry = Object.values(bundle).find(item => item.type === 'chunk' && item.isEntry && item.name === 'app')
      if (!entry) this.error('Missing hashed application entry')
      const entryUrl = prefix + entry.fileName
      const html = bundle['index.html']
      if (html && html.type === 'asset') {
        html.source = String(html.source)
          .replace('<!-- frontend-build-identity -->', `<meta name="app-build-id" content="${buildId}"><meta name="app-entry-url" content="${entryUrl}"><meta name="app-build-info-url" content="${prefix}build-info.json">`)
          .replace('src="/browser-compatibility.js"', `src="${prefix}browser-compatibility.js?v=${buildId}"`)
          .replace('src="/startup-recovery.js"', `src="${prefix}startup-recovery.js?v=${buildId}"`)
      }
      // 旧HTML的稳定入口只负责加载同一份hash模块图，避免查询参数入口与反向import形成双实例。
      this.emitFile({ type: 'asset', fileName: 'app-entry.js', source: `import '${entryUrl}';` })
      this.emitFile({ type: 'asset', fileName: 'build-info.json', source: JSON.stringify({ buildId, entry: entryUrl, contract: 'frontend-build/v1' }) })
    },
  }
}

function browserGatedAppEntryPlugin() {
  return {
    name: 'browser-gated-app-entry',
    configureServer(server) {
      server.middlewares.use((request, _response, next) => {
        const [pathname, query] = String(request.url || '').split('?', 2)
        if (pathname === '/app-entry.js') {
          request.url = `/src/bootstrap.js${query ? `?${query}` : ''}`
        }
        next()
      })
    }
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, __dirname, '')
  const base = process.env.VITE_DATAGOV_BASE_PATH || env.VITE_DATAGOV_BASE_PATH || '/'
  if (!/^\/(?:[A-Za-z0-9_-]+\/)*$/.test(base)) {
    throw new Error('VITE_DATAGOV_BASE_PATH must be an absolute path ending with /')
  }
  const apiProxyTarget = process.env.VITE_API_PROXY_TARGET || env.VITE_API_PROXY_TARGET || 'http://localhost:18181'

  return {
    // 独立缓存归属项目根目录，避免共享node_modules时被同步服务的预构建覆盖。
    cacheDir: path.resolve(__dirname, 'node_modules/.vite-main-frontend'),
    base,
    css: {
      postcss: { plugins: (process.env.VITE_DATAGOV_SHELL || env.VITE_DATAGOV_SHELL) === 'ontoplato' ? [ontoplatoAccentPlugin()] : [] },
    },
    plugins: [vue(), browserGatedAppEntryPlugin(), frontendBuildIdentityPlugin(base)],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src')
      }
    },
    server: {
      port: parseInt(env.VITE_PORT || '3002'),
      host: '0.0.0.0',
      allowedHosts: true,
      // 本地验收期间保持页面和运行时上下文稳定；修改文件后通过手动刷新取新产物。
      watch: null,
      hmr: false,
      proxy: {
        '/plugins/remote-ui': {
          target: apiProxyTarget,
          changeOrigin: true,
          rewrite: requestPath => requestPath.replace(/^\/plugins\/remote-ui/, '/api/v1/plugins/remote-ui')
        },
        '/api': {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true
        }
      }
    },
    preview: {
      port: parseInt(env.VITE_PREVIEW_PORT || '8086'),
      host: '0.0.0.0',
      proxy: {
        '/plugins/remote-ui': {
          target: apiProxyTarget,
          changeOrigin: true,
          rewrite: requestPath => requestPath.replace(/^\/plugins\/remote-ui/, '/api/v1/plugins/remote-ui')
        },
        '/api': {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true
        }
      }
    },
    build: {
      minify: mode === 'production',
      sourcemap: mode !== 'production',
      rollupOptions: {
        input: {
          index: path.resolve(__dirname, './index.html'),
          app: path.resolve(__dirname, './src/bootstrap.js')
        },
        output: {
          entryFileNames: resolveEntryFileName,
          manualChunks: resolveManualChunk
        }
      }
    }
  }
})
