import { defineConfig } from '../../ui/node_modules/vite/dist/node/index.js';
import vue from '../../ui/node_modules/@vitejs/plugin-vue/dist/index.mjs';
import { fileURLToPath } from 'node:url';
const here = path => fileURLToPath(new URL(path, import.meta.url));
const src = here('../../ui/src');
// Resolve the original app's globally registered controls locally, without altering template or style blocks.
const localBindings = {
  name: 'gewu-original-bindings', enforce: 'pre',
  transform(code, id) {
    if (!id.endsWith('.vue') || !code.includes('<script setup>')) return;
    const bind = [];
    if (code.includes('<a-button')) bind.push("import AButton from 'ant-design-vue/es/button';");
    if (code.includes('<a-tooltip')) bind.push("import ATooltip from 'ant-design-vue/es/tooltip';");
    if (code.includes('$t(')) bind.push("import { t as $t } from '@/i18n';");
    if (bind.length) return { code: code.replace('<script setup>', '<script setup>\n' + bind.join('\n') + '\n'), map:null };
  },
  generateBundle(_, bundle) {
    const chunks = Object.values(bundle).filter(item => item.type === 'chunk');
    if (chunks.length !== 1) this.error('Expected one ESM entry');
    const modules = Object.keys(chunks[0].modules);
    if (modules.some(id => /\/src\/(api|stores)\/|\/shims\//.test(id))) this.error('Governance API, store or shim entered UI package');
    for (const name of ['WorkbenchRelationGraph.vue','WorkbenchCanvasZoom.vue','ProjectionCanvas.vue','ant-design-vue/es/button/', 'ant-design-vue/es/tooltip/']) {
      if (!modules.some(id => id.includes(name))) this.error('Missing original: ' + name);
    }
    if (chunks[0].imports.some(name => !['vue','@ontomato/sdk/panel'].includes(name))) this.error('Unexpected host import');
  }
};
export default defineConfig({
  root:here('.'), plugins:[localBindings, vue()], resolve:{alias:{'@':src}},
  define:{'process.env.NODE_ENV':JSON.stringify('production')},
  build:{ cssCodeSplit:false, lib:{entry:here('index.mjs'),formats:['es'],fileName:()=> 'index.mjs'},
    rollupOptions:{external:['vue','@ontomato/sdk/panel'],output:{inlineDynamicImports:true,assetFileNames:'[name][extname]'}} }
});
