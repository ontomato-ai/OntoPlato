<template>
  <a-drawer
    :open="open"
    title="自定义流程使用说明"
    :width="drawerWidth"
    :body-style="{ padding: '16px 18px' }"
    @close="close"
  >
    <div class="flow-guide">
      <header class="flow-guide-hero">
        <span class="flow-guide-eyebrow">知其然，也知其所以然</span>
        <h2>自定义流程 = 一条可版本化的同步编排</h2>
        <p>
          标准数据发布、问数语义、结构同步是固定管线；当你需要特殊转换、多步依赖、条件判断时，
          才用自定义流程。标准同步本身是完整管道，不放进流程。
        </p>
      </header>

      <a-tabs v-model:activeKey="activeTab" size="small" class="flow-guide-tabs">
        <a-tab-pane key="what" tab="是什么">
          <section class="flow-guide-section">
            <h3>先判断：该不该用自定义流程</h3>
            <div class="flow-guide-compare">
              <article class="flow-guide-card">
                <strong>用「概览 → 数据发布」就够了</strong>
                <ul>
                  <li>按本体和映射把数据推到数据库 / ONN / M3</li>
                  <li>把 ontomap、术语、知识推送到问数系统</li>
                  <li>固定结构的全量 / 增量发布</li>
                </ul>
              </article>
              <article class="flow-guide-card is-accent">
                <strong>才需要「自定义流程」</strong>
                <ul>
                  <li>标准规则表达不了的清洗、转换或外部调用</li>
                  <li>多个步骤有先后依赖，或需要条件判断</li>
                  <li>需要版本化、连接校验、执行日志和失败恢复</li>
                </ul>
              </article>
            </div>

            <div class="flow-guide-decision">
              <div class="flow-guide-decision-node">需要写代码或调用外部系统？</div>
              <span class="flow-guide-arrow">↓ 是</span>
              <div class="flow-guide-decision-node">多个步骤有依赖或条件？</div>
              <span class="flow-guide-arrow">↓ 是</span>
              <div class="flow-guide-decision-node is-accent">用自定义流程</div>
              <span class="flow-guide-arrow">↓ 否</span>
              <div class="flow-guide-decision-node">用「概览 → 数据发布」的固定管线</div>
            </div>

            <div class="flow-guide-callout">
              <strong>一句话理解</strong>
              <p>
                普通同步是“把这份数据按标准规则发出去”；自定义流程是“按你排好的步骤，
                依次执行脚本、条件和汇总”。
              </p>
            </div>
          </section>
        </a-tab-pane>

        <a-tab-pane key="how" tab="怎么用">
          <section class="flow-guide-section">
            <h3>从零到跑通，五步</h3>
            <div class="flow-guide-steps">
              <article>
                <i>1</i>
                <div><strong>准备脚本</strong><span>AI 生成草稿、手动编写或上传文件，发布后成为可用版本。</span></div>
              </article>
              <article>
                <i>2</i>
                <div><strong>新建流程</strong><span>简单场景用「快速创建」；多步骤用「高级编排」。</span></div>
              </article>
              <article>
                <i>3</i>
                <div><strong>添加节点并连线</strong><span>新节点默认接上一步；只允许依赖前面步骤，避免循环。</span></div>
              </article>
              <article>
                <i>4</i>
                <div><strong>发布流程版本</strong><span>发布时校验节点、脚本、依赖和条件结构；失败会指出具体缺什么。</span></div>
              </article>
              <article>
                <i>5</i>
                <div><strong>先连接校验，再正式运行</strong><span>连接校验检查连接与执行器，不执行用户 SQL；通过后运行并查看表级明细。</span></div>
              </article>
            </div>

            <div class="flow-guide-two">
              <article class="flow-guide-card">
                <strong>快速创建</strong>
                <p>选一个已发布脚本 → 命名 → 发布。系统自动生成单节点流程，适合“只跑一个脚本”。</p>
              </article>
              <article class="flow-guide-card">
                <strong>高级编排</strong>
                <p>用脚本 / 条件 / 汇总组合多步骤，配置依赖、执行顺序和发布前检查。</p>
              </article>
            </div>

            <div class="flow-guide-callout">
              <strong>发布前检查看什么</strong>
              <p>流程名、节点必填项、脚本是否 ready、条件字段路径和值是否完整。</p>
            </div>
          </section>
        </a-tab-pane>

        <a-tab-pane key="principle" tab="原理">
          <section class="flow-guide-section">
            <h3>核心概念：节点、依赖、执行顺序</h3>
            <div class="flow-guide-node-grid">
              <article class="flow-guide-node">
                <span class="flow-guide-node-icon">⌘</span>
                <strong>脚本</strong>
                <p>执行一段 Python / Java / JavaScript；只访问发布时选定的目标连接。</p>
              </article>
              <article class="flow-guide-node">
                <span class="flow-guide-node-icon">?</span>
                <strong>条件</strong>
                <p>读取上游输出字段，等于指定值才继续；不满足时下游节点会被跳过。</p>
              </article>
              <article class="flow-guide-node">
                <span class="flow-guide-node-icon">Σ</span>
                <strong>汇总</strong>
                <p>收集上游输出，作为整条流程的统一结果；不执行额外业务逻辑。</p>
              </article>
            </div>

            <h3>执行链路</h3>
            <div class="flow-guide-pipeline">
              <span>发布版本</span>
              <i>→</i>
              <span>冻结流程/脚本</span>
              <i>→</i>
              <span>执行器领取</span>
              <i>→</i>
              <span>按依赖执行节点</span>
              <i>→</i>
              <span>条件跳过 / 汇总</span>
              <i>→</i>
              <span>结果与日志写回</span>
            </div>

            <h3>版本一致性：为什么改流程不会影响历史</h3>
            <div class="flow-guide-version">
              <div>
                <span>脚本版本</span>
                <strong>v1 → v2 → v3</strong>
                <em>每次发布生成新版本，不覆盖旧源码</em>
              </div>
              <div>
                <span>流程版本</span>
                <strong>F1 → F2</strong>
                <em>节点、依赖、条件一起冻结</em>
              </div>
              <div>
                <span>运行快照</span>
                <strong>Run #A</strong>
                <em>绑定发布时的版本和目标快照</em>
              </div>
            </div>

            <div class="flow-guide-facts">
              <div><span>节点上限</span><strong>1~100 个</strong></div>
              <div><span>默认脚本超时</span><strong>300 秒</strong></div>
              <div><span>执行器</span><strong>共享 worker</strong></div>
              <div><span>失败恢复</span><strong>复用已完成节点</strong></div>
            </div>

            <div class="flow-guide-callout">
              <strong>为什么需要执行器</strong>
              <p>
                脚本和 DAG 不直接跑在页面上，而是由共享执行器领取任务；执行器不在线时任务会等待，
                不会在浏览器里执行任意代码。脚本凭据由运行时注入，日志中的敏感值会被脱敏。
              </p>
            </div>
          </section>
        </a-tab-pane>

        <a-tab-pane key="faq" tab="常见问题">
          <section class="flow-guide-section">
            <a-collapse ghost>
              <a-collapse-panel key="1" header="发布后为什么不能运行？">
                流程需要至少一个可用节点；脚本节点必须选择 ready 的脚本。发布前检查会列出缺什么。
              </a-collapse-panel>
              <a-collapse-panel key="2" header="条件和汇总有什么区别？">
                条件负责判断“继续不继续”，下游可能被跳过；汇总只收集上游结果，不做判断。
              </a-collapse-panel>
              <a-collapse-panel key="3" header="条件为什么一直不生效？">
                条件读取的是上游输出对象里的字段路径，不是任意表达式；路径不存在或类型不一致时不会命中。
              </a-collapse-panel>
              <a-collapse-panel key="4" header="改了流程会影响已经跑过的记录吗？">
                不会。每次发布生成新的固定版本，历史运行仍绑定旧版本和旧目标快照。
              </a-collapse-panel>
              <a-collapse-panel key="5" header="脚本失败后能只重跑失败节点吗？">
                可以。失败恢复会复用已完成节点；写外部系统且非幂等的脚本不要开启「可安全重试」。
              </a-collapse-panel>
              <a-collapse-panel key="6" header="AI 生成的脚本和人工上传的怎么区分？">
                脚本版本带来源标记：AI 生成、人工编写、上传文件；AI 生成只是草稿，发布前仍需人工确认。
              </a-collapse-panel>
              <a-collapse-panel key="7" header="目标系统在哪里配置？">
                在「数据同步 → 概览」页底部的「目标系统」区块配置（点上方的「管理目标」展开）；自定义流程不重复维护连接，脚本节点直接复用目标连接。
              </a-collapse-panel>
              <a-collapse-panel key="8" header="为什么新建脚本/流程不需要选择本体版本？">
                流程不设全局本体版本，因为不同节点可能来自不同快照。脚本发布时固定当前冻结血缘、目标连接和插件版本；
                发布后版本各自固定，后续本体变更不会改写历史运行。
              </a-collapse-panel>
              <a-collapse-panel key="9" header="标准同步为什么不放进自定义流程？">
                标准同步是一条完整发布管道，不是原子步骤；流程节点只编排脚本、条件和汇总。
                需要标准同步时请从「概览」的数据发布进入；需要同步后处理时，应以“标准同步完成”作为触发条件，
                而不是把整条管道嵌套进流程。
              </a-collapse-panel>
            </a-collapse>
          </section>
        </a-tab-pane>
      </a-tabs>
    </div>

    <template #footer>
      <div class="flow-guide-footer">
        <a-button @click="close">知道了</a-button>
        <a-button type="primary" @click="startFlow">去新建流程</a-button>
      </div>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  open: { type: Boolean, default: false },
})
const emit = defineEmits(['update:open', 'start-flow'])
const activeTab = ref('what')
const drawerWidth = computed(() => Math.max(620, Math.min(980, (window.innerWidth || 980) - 24)))

function close() {
  emit('update:open', false)
}

function startFlow() {
  emit('start-flow')
  close()
}
</script>

<style scoped>
.flow-guide {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.flow-guide-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
.flow-guide-hero {
  padding: 14px 16px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #f8fafc;
}
.flow-guide-eyebrow {
  color: #6366f1;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.3px;
}
.flow-guide-hero h2 {
  margin: 5px 0 6px;
  color: #111827;
  font-size: 18px;
}
.flow-guide-hero p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.75;
}
.flow-guide-tabs :deep(.ant-tabs-tab) {
  font-size: 12px;
}
.flow-guide-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.flow-guide-section h3 {
  margin: 2px 0 0;
  color: #334155;
  font-size: 13px;
}
.flow-guide-compare,
.flow-guide-two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.flow-guide-card {
  padding: 12px 13px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.flow-guide-card.is-accent {
  border-color: #c7d2fe;
  background: #eef2ff;
}
.flow-guide-card strong {
  color: #111827;
  font-size: 12.5px;
}
.flow-guide-card p,
.flow-guide-card ul {
  margin: 7px 0 0;
  color: #64748b;
  font-size: 11px;
  line-height: 1.7;
}
.flow-guide-card ul {
  padding-left: 16px;
}
.flow-guide-decision {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.flow-guide-decision-node {
  min-width: 240px;
  padding: 7px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: #475569;
  font-size: 11.5px;
  text-align: center;
}
.flow-guide-decision-node.is-accent {
  border-color: #a5b4fc;
  background: #eef2ff;
  color: #4338ca;
  font-weight: 600;
}
.flow-guide-arrow {
  color: #94a3b8;
  font-size: 10.5px;
}
.flow-guide-callout {
  padding: 11px 13px;
  border-radius: 10px;
  background: #f8fafc;
}
.flow-guide-callout strong {
  color: #334155;
  font-size: 11.5px;
}
.flow-guide-callout p {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 11px;
  line-height: 1.7;
}
.flow-guide-steps {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.flow-guide-steps article {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 11px;
  border: 1px solid #eef2f7;
  border-radius: 9px;
  background: #fff;
}
.flow-guide-steps i {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #e0e7ff;
  color: #4338ca;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
}
.flow-guide-steps div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.flow-guide-steps strong {
  color: #111827;
  font-size: 12px;
}
.flow-guide-steps span {
  color: #64748b;
  font-size: 11px;
  line-height: 1.6;
}
.flow-guide-node-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.flow-guide-node {
  padding: 11px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.flow-guide-node-icon {
  color: #6366f1;
  font-size: 16px;
  font-weight: 700;
}
.flow-guide-node strong {
  display: block;
  margin-top: 2px;
  color: #111827;
  font-size: 12.5px;
}
.flow-guide-node p {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 11px;
  line-height: 1.65;
}
.flow-guide-pipeline {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 11px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.flow-guide-pipeline span {
  padding: 4px 8px;
  border-radius: 6px;
  background: #fff;
  color: #475569;
  font-size: 10.5px;
}
.flow-guide-pipeline i {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
}
.flow-guide-version {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.flow-guide-version div {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 11px;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: #fff;
}
.flow-guide-version span {
  color: #94a3b8;
  font-size: 10.5px;
}
.flow-guide-version strong {
  color: #4338ca;
  font-size: 13px;
}
.flow-guide-version em {
  color: #64748b;
  font-size: 10.5px;
  font-style: normal;
  line-height: 1.55;
}
.flow-guide-facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}
.flow-guide-facts div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 10px;
  border-radius: 9px;
  background: #f8fafc;
}
.flow-guide-facts span {
  color: #94a3b8;
  font-size: 10px;
}
.flow-guide-facts strong {
  color: #111827;
  font-size: 11.5px;
}
@media (max-width: 760px) {
  .flow-guide-compare,
  .flow-guide-two,
  .flow-guide-node-grid,
  .flow-guide-version {
    grid-template-columns: 1fr;
  }
  .flow-guide-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
