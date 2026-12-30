import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { embedSyncView } from './sync-layout.mjs'

const here = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(here, '../../../..')
const syncFrontend = path.join(repoRoot, 'services/sync-engine/frontend')
const syncSrc = path.join(syncFrontend, 'src')

export default defineConfig({
  root: here,
  plugins: [{
    name: 'gewu-sync-panel',
    enforce: 'pre',
    transform(code, id) {
      if (!id.replaceAll('\\', '/').includes('/sync-engine/frontend/src/') || !/\.(vue|js)$/.test(id)) return
      return embedSyncView(path.basename(id), code)
    },
  }, vue()],
  resolve: {
    alias: [
      { find: '@gewu/ontology-publish', replacement: path.join(here, '../shared/platform-ontology-publish.mjs') },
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
