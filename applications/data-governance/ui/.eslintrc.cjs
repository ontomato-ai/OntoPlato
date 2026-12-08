module.exports = {
  root: true,
  env: {
    browser: true,
    es2021: true,
    node: true,
  },
  extends: [
    'plugin:vue/vue3-recommended',
    'eslint:recommended',
  ],
  parserOptions: {
    ecmaVersion: 2021,
    sourceType: 'module',
  },
  rules: {
    // Vue 3 Composition API
    'vue/component-api-style': ['error', ['script-setup', 'composition']],
    'vue/component-tags-order': ['error', {
      order: ['script', 'template', 'style'],
    }],
    
    // 禁止 console.log（开发环境可改为 warn）
    'no-console': process.env.NODE_ENV === 'production' ? 'warn' : 'off',
    
    // 禁止 debugger
    'no-debugger': process.env.NODE_ENV === 'production' ? 'warn' : 'off',
    
    // 强制使用 === 和 !==
    'eqeqeq': ['error', 'always'],
    
    // 强制使用 let 或 const
    'no-var': 'error',
    
    // 强制使用箭头函数
    'prefer-arrow-callback': 'error',
    'prefer-template': 'error',
    
    // 强制使用 const 声明不会重新赋值的变量
    'prefer-const': 'error',

    // 禁止「上一行以表达式结尾、下一行以 ( [ ` 开头」的隐式分号陷阱：
    // 例 x = data 换行 (data?.list || []).forEach(...) 会被解析成 data(...) 调用，
    // 生产压缩后报「ce is not a function」（2026-09-13 1:1 快速建模弹框真实踩坑）。
    'no-unexpected-multiline': 'error',
    
    // 强制对象字面量的 key 排序
    'sort-keys': ['warn', 'asc', { caseSensitive: false }],
    
    // 关闭缩进检查（由 prettier 处理）
    'indent': 'off',
    
    // Vue 相关规则
    'vue/multi-word-component-names': 'off',
    'vue/no-v-html': 'warn',
    'vue/require-default-prop': 'off',
    'vue/require-explicit-emits': 'warn',
    'vue/v-on-event-hyphenation': ['warn', 'always'],
  },
  globals: {
    defineProps: 'readonly',
    defineEmits: 'readonly',
    defineExpose: 'readonly',
    withDefaults: 'readonly',
  },
};
