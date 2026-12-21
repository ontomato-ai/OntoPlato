import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(here, '../../../..')
const syncFrontend = path.join(repoRoot, 'services/sync-engine/frontend')
const syncSrc = path.join(syncFrontend, 'src')

export default defineConfig({
  root: here,
  plugins: [{
    name: 'gewu-sync-read-availability',
    enforce: 'pre',
    transform(code, id) {
      if (!id.replaceAll('\\', '/').endsWith('/views/v2/SyncRunsV2.vue')) return
      // These auxiliary lists catch missing reads as []. Do not report a
      // false zero or route users back to the same view via a catch-all.
      for (const key of ['apiDispatches', 'flowTasks']) {
        const count = `count: ${key}.value.length`
        if (!code.includes(count)) throw new Error(`Missing source option: ${key}`)
        code = code.replace(count, "count: '未接入', disabled: true")
      }
      return code.replace('Promise.allSettled([loadTargets(), loadFlow(), loadApiDispatches()])', 'loadTargets()')
    },
  }, vue()],
  resolve: {
    alias: [
      { find: /^@\/utils\/request(?:\.ts)?$/, replacement: path.join(here, 'src/request-bridge.js') },
      { find: /^@\//, replacement: `${syncSrc}/` },
    ],
  },
  define: {
    __VUE_OPTIONS_API__: 'true',
    __VUE_PROD_DEVTOOLS__: 'false',
    __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: 'false',
    'process.env.NODE_ENV': '"production"',
  },
  build: {
    target: 'es2020',
    cssCodeSplit: false,
    outDir: path.join(here, 'dist'),
    emptyOutDir: true,
    minify: 'esbuild',
    sourcemap: false,
    lib: {
      entry: path.join(here, 'src/entry.js'),
      formats: ['es'],
      fileName: () => 'gewu-data-sync.mjs',
    },
    rollupOptions: {
      external: ['vue', '@ontomato/sdk/panel'],
      output: {
        inlineDynamicImports: true,
        assetFileNames: 'gewu-data-sync.[ext]',
      },
    },
  },
})
