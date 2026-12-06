import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, type DefaultTheme } from 'vitepress'
import { externalLinksMarkdownItPlugin } from './site-utils.mjs'

const docsRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const manifest = JSON.parse(fs.readFileSync(new URL('../site-versions.json', import.meta.url), 'utf8'))
const versions = process.env.DOCS_VERSIONS_JSON
  ? JSON.parse(process.env.DOCS_VERSIONS_JSON)
  : manifest.versions
const base = process.env.DOCS_BASE || '/'
const siteOrigin = (process.env.DOCS_SITE_ORIGIN || 'https://docs.ontomato.ai').replace(/\/$/, '')
const repositoryUrl = process.env.DOCS_REPOSITORY_URL || 'https://github.com/ontomato-ai/OntoPlato'
const repositoryRef = process.env.DOCS_REPOSITORY_REF || 'develop'
const versionLabel = process.env.DOCS_VERSION_LABEL || 'Docs'

const versionItems = versions.map((version: { label: string; path: string }) => ({
  text: version.label,
  link: `${siteOrigin}${version.path}`,
  target: '_self'
}))

function sidebarPageExists(link: string, locale: 'zh' | 'en') {
  const cleanLink = link.split(/[?#]/)[0].replace(/^\//, '').replace(/\/$/, '')
  const pagePath = locale === 'en' ? cleanLink.replace(/^en\/?/, '') : cleanLink
  const sourcePath = pagePath ? `${locale}/${pagePath}.md` : `${locale}/README.md`
  return fs.existsSync(path.join(docsRoot, sourcePath))
}

function filterExistingSidebarPages(items: DefaultTheme.SidebarItem[], locale: 'zh' | 'en') {
  return items.map((section) => ({
    ...section,
    items: (section.items || []).filter((item) => 'link' in item && item.link && sidebarPageExists(item.link, locale))
  }))
}

function zhSidebar(): DefaultTheme.SidebarItem[] {
  return [
    {
      text: '入门',
      items: [{ text: '快速入门', link: '/quickstart' }, { text: '制造经营示例', link: '/manufacturing-demo' }]
    },
    {
      text: '概念与架构',
      items: [{ text: '架构', link: '/architecture' }]
    },
    {
      text: '能力指南',
      items: [
        { text: '模型与数据', link: '/capabilities/model-and-data' },
        { text: '查询与指标', link: '/capabilities/query-and-metrics' },
        { text: '动作与工作流', link: '/capabilities/actions-and-workflows' },
        { text: '身份与访问', link: '/capabilities/identity-and-access' },
        { text: '应用与工作台', link: '/capabilities/apps-and-workbench' },
        { text: '智能体与技能', link: '/capabilities/agents-and-skills' },
        { text: '可配置对象视图', link: '/capabilities/object-views' }
      ]
    },
    {
      text: '部署与运维',
      items: [
        { text: '安装 OntoPlato', link: '/deployment/install' },
        { text: '配置 OntoPlato', link: '/deployment/configuration' },
        { text: '运维', link: '/deployment/operations' },
        { text: '存量定时任务升级', link: '/deployment/platform-schedules-upgrade' },
        { text: '构建与发布', link: '/deployment/build-and-release' },
        { text: '本地开发与构建', link: '/deployment/development' }
      ]
    },
    {
      text: '扩展',
      items: [
        { text: '数据适配器插件', link: '/capabilities/data-adapter-plugins' },
        { text: '身份插件开发与安装', link: '/identity-plugins/development-and-install' }
      ]
    },
    {
      text: '参考',
      items: [{ text: '接入接口', link: '/reference/interfaces' }]
    },
    {
      text: '版本说明',
      items: []
    }
  ]
}

function enSidebar(): DefaultTheme.SidebarItem[] {
  return [
    {
      text: 'Get started',
      items: [{ text: 'Quickstart', link: '/en/quickstart' }, { text: 'Manufacturing sample', link: '/en/manufacturing-demo' }]
    },
    {
      text: 'Concepts and architecture',
      items: [{ text: 'Architecture', link: '/en/architecture' }]
    },
    {
      text: 'Capability guides',
      items: [
        { text: 'Model and data', link: '/en/capabilities/model-and-data' },
        { text: 'Query and metrics', link: '/en/capabilities/query-and-metrics' },
        { text: 'Actions and workflows', link: '/en/capabilities/actions-and-workflows' },
        { text: 'Identity and access', link: '/en/capabilities/identity-and-access' },
        { text: 'Apps and workbench', link: '/en/capabilities/apps-and-workbench' },
        { text: 'Agents and skills', link: '/en/capabilities/agents-and-skills' },
        { text: 'Configurable object views', link: '/en/capabilities/object-views' }
      ]
    },
    {
      text: 'Deploy and operate',
      items: [
        { text: 'Install OntoPlato', link: '/en/deployment/install' },
        { text: 'Configure OntoPlato', link: '/en/deployment/configuration' },
        { text: 'Operations', link: '/en/deployment/operations' },
        { text: 'Upgrade existing schedules', link: '/en/deployment/platform-schedules-upgrade' },
        { text: 'Build and release', link: '/en/deployment/build-and-release' },
        { text: 'Local development and build', link: '/en/deployment/development' }
      ]
    },
    {
      text: 'Extend',
      items: [
        { text: 'Data adapter plugins', link: '/en/capabilities/data-adapter-plugins' },
        { text: 'Identity plugin development and installation', link: '/en/identity-plugins/development-and-install' }
      ]
    },
    {
      text: 'Reference',
      items: [{ text: 'Interfaces', link: '/en/reference/interfaces' }]
    },
    {
      text: 'Release notes',
      items: []
    }
  ]
}

export default defineConfig({
  title: 'OntoPlato',
  description: 'OntoPlato documentation',
  base,
  ...(process.env.DOCS_OUT_DIR ? { outDir: process.env.DOCS_OUT_DIR } : {}),
  cleanUrls: true,
  // Repository links outside docs/ are rewritten to GitHub by the markdown plugin below;
  // they do not exist as VitePress pages, so the dead-link checker must not treat them as pages.
  ignoreDeadLinks: [
    (url: string) =>
      /(?:^|\/)\.\.(?:\/|$)/.test(url) &&
      /(?:^|\/)(apps|applications|deploy|dev|docker|packages|scripts|skills)(?:\/|$)/.test(url)
  ],
  srcExclude: ['README.md', 'AGENTS.md', 'glossary.md', 'templates/**', 'design/**'],
  rewrites: {
    'zh/README.md': 'index.md',
    'en/README.md': 'en/index.md',
    'zh/:rest*': ':rest*'
  },
  markdown: {
    config(md) {
      md.use(externalLinksMarkdownItPlugin, {
        docsRoot,
        repositoryRef,
        repositoryUrl
      })
      for (const rule of ['code_inline', 'fence']) {
        const render = md.renderer.rules[rule]
        if (!render) continue
        md.renderer.rules[rule] = (tokens, index, options, env, self) =>
          render(tokens, index, options, env, self).replace('<code', '<code v-pre')
      }
    }
  },
  locales: {
    root: {
      label: '简体中文',
      lang: 'zh-CN',
      title: 'OntoPlato',
      description: 'OntoPlato 文档',
      themeConfig: {
        nav: [{ text: versionLabel, items: versionItems }],
        sidebar: filterExistingSidebarPages(zhSidebar(), 'zh'),
        outline: { level: [2, 3], label: '本页内容' },
        docFooter: { prev: '上一页', next: '下一页' },
        darkModeSwitchLabel: '外观',
        sidebarMenuLabel: '菜单',
        returnToTopLabel: '回到顶部',
        langMenuLabel: '语言'
      }
    },
    en: {
      label: 'English',
      lang: 'en',
      title: 'OntoPlato',
      description: 'OntoPlato documentation',
      themeConfig: {
        nav: [{ text: versionLabel, items: versionItems }],
        sidebar: filterExistingSidebarPages(enSidebar(), 'en'),
        outline: { level: [2, 3], label: 'On this page' }
      }
    }
  },
  themeConfig: {
    search: { provider: 'local' },
    socialLinks: [{ icon: 'github', link: repositoryUrl }]
  }
})
