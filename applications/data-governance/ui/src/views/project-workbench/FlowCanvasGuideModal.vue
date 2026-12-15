<template>
  <a-modal
    :open="open"
    :footer="null"
    :width="1120"
    :title="null"
    wrap-class-name="flow-guide-modal"
    @cancel="emit('close')"
  >
    <div class="flow-guide">
      <header class="flow-guide-head">
        <strong>{{ $t('业务流程画布说明') }}</strong>
        <p>{{ $t('业务流程是什么、系统怎么用它、它为什么重要、以及怎么建——附常见业务流程实例。') }}</p>
      </header>

      <!-- 左栏：说明内容（关系 / 用法 / 重要性 / 建模方法） -->
      <div class="flow-guide-main">
      <!-- 1. 与本体建模、知识资产的关系 -->
      <section class="flow-guide-section">
        <h3><BranchesOutlined /> {{ $t('与本体建模、知识资产的关系') }}</h3>
        <p> {{ $t('业务流程画布把「谁、在什么状态下、做什么、怎么流转」写成结构化业务事实。 它向上承接知识资产，向下支撑本体建模，是本体建模最直接的业务依据源：') }} </p>
        <div class="flow-guide-chain">
          <span class="flow-guide-chip flow-guide-chip--flow">{{ $t('业务流程画布') }}</span>
          <i class="flow-guide-link">{{ $t('保存即沉淀') }}</i>
          <span class="flow-guide-chip flow-guide-chip--asset">{{ $t('知识资产') }}<br>{{ $t('对象 / 动作 / 状态属性 / 决策规则 / 关系') }}</span>
          <i class="flow-guide-link">{{ $t('依据支撑') }}</i>
          <span class="flow-guide-chip flow-guide-chip--onto">{{ $t('本体建模') }}<br>{{ $t('对象 / 关系 / 属性 / 规则') }}</span>
          <i class="flow-guide-link">{{ $t('驱动') }}</i>
          <span class="flow-guide-chip flow-guide-chip--data">{{ $t('数据映射') }}<br>{{ $t('与发布管道') }}</span>
        </div>
        <p class="flow-guide-backflow"> {{ $t('反向回流：已确认的本体对象与知识资产通过「AI 补全」回到画布，校验并补全流程； 本体引用让每个流程元素都能追溯到它支撑的对象、属性与关系。') }} </p>
      </section>

      <!-- 2. 本系统如何使用它 -->
      <section class="flow-guide-section">
        <h3><ThunderboltOutlined /> {{ $t('本系统如何使用它') }}</h3>
        <ul class="flow-guide-list">
          <li><strong>{{ $t('保存即沉淀') }}</strong>{{ $t('：画布每次保存，后端自动把流程内容同步为知识资产（新资产状态为候选，幂等）： 泳道 → 业务对象；任务/事件 → 对象动作/函数；状态「对象.状态」 → 对象状态属性； 判断 → 决策规则（出边即条件）；流转 label → 关系谓词。') }}</li>
          <li><strong>{{ $t('AI 补全') }}</strong>{{ $t('：基于项目知识资产与文档依据，补全节点、状态与流转（只依据知识本身，不编造）。') }}</li>
          <li><strong>{{ $t('沉淀到知识资产') }}</strong>{{ $t('：详情浮框底部的按钮可随时手动一键同步。') }}</li>
          <li><strong>{{ $t('建模依据') }}</strong>{{ $t('：本体建模时，流程节点、流转与参与者作为依据被引用，AI 建模助手据此生成并校验对象、关系与规则。') }}</li>
        </ul>
      </section>

      <!-- 3. 重要性与对业务的引领性 -->
      <section class="flow-guide-section">
        <h3><SafetyCertificateOutlined /> {{ $t('重要性与对业务的引领性') }}</h3>
        <div class="flow-guide-cards">
          <div class="flow-guide-card">
            <strong>{{ $t('流程先于结构') }}</strong>
            <p>{{ $t('先讲清楚业务怎么运转，再谈数据结构。流程画布是业务与数据之间的“翻译层”。') }}</p>
          </div>
          <div class="flow-guide-card">
            <strong>{{ $t('依据可追溯') }}</strong>
            <p>{{ $t('每个对象、动作、关系都有流程出处，建模决策可回查、可评审。') }}</p>
          </div>
          <div class="flow-guide-card">
            <strong>{{ $t('口径统一') }}</strong>
            <p>{{ $t('业务、数据、AI 使用同一套语言（参与者/任务/状态/流转），不再各说各话。') }}</p>
          </div>
          <div class="flow-guide-card">
            <strong>{{ $t('沉淀为资产') }}</strong>
            <p>{{ $t('流程沉淀进本体后，驱动数据映射规则与发布管道，成为可持续运营的业务资产。') }}</p>
          </div>
        </div>
      </section>

      <!-- 4. 应该如何建模 -->
      <section class="flow-guide-section">
        <h3><PartitionOutlined /> {{ $t('应该如何建模') }}</h3>
        <div class="flow-guide-kind-grid">
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-lane" /><strong>{{ $t('泳道 = 参与者') }}</strong>
            <p>{{ $t('每条泳道一个参与者（订单、客户、承运方…）。参与者是项目级共享资源，跨流程复用。') }}</p>
          </div>
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-activity" /><strong>{{ $t('任务 = 动作') }}</strong>
            <p>{{ $t('参与者执行的动作，命名用“动宾”业务语言，如「寄回商品」「仓库收货」。') }}</p>
          </div>
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-gateway" /><strong>{{ $t('判断 = 决策规则') }}</strong>
            <p>{{ $t('名称即规则名，每条出边写条件（通过/拒绝、合格/不合格），沉淀为决策规则。') }}</p>
          </div>
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-state" /><strong>{{ $t('状态 = 对象.状态') }}</strong>
            <p>{{ $t('状态挂在所属对象上（如「订单.待发货」），状态与类型分离，不单独建子类。') }}</p>
          </div>
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-event" /><strong>{{ $t('事件 = 事实触发') }}</strong>
            <p>{{ $t('有独立时间窗口的事实，如「支付超时」「包裹签收」。') }}</p>
          </div>
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-participant" /><strong>{{ $t('对象 = 被流转物') }}</strong>
            <p>{{ $t('被流转/被处理的对象（如退货单、工单），是候选本体对象。') }}</p>
          </div>
          <div class="flow-guide-kind">
            <i class="flow-guide-dot tone-startend" /><strong>{{ $t('开始 / 结束 = 流程边界') }}</strong>
            <p>{{ $t('每条流程有且只有一个开始与一个结束；多入口拆成多条流程，多出口收敛到唯一结束、结果差异用状态表达。') }}</p>
          </div>
        </div>
        <div class="flow-guide-granularity">
          <strong>{{ $t('业务颗粒度怎么划分') }}</strong>
          <p>{{ $t('一个业务流程 = 一个业务目标、一个开始、一个结束。入口触发不同 → 拆成多条流程（同一业务目标确需共用下游时，用一个开始 + 入口判断分流）；结果出口不同 → 收敛到唯一结束，用状态节点表达差异；节点超过约 20 个或出现可复用的独立阶段 → 按阶段拆成子流程，子流程入口用事件节点衔接。') }}</p>
        </div>
        <ul class="flow-guide-list flow-guide-list--compact">
          <li>{{ $t('流转要写明动作或条件，谓词能成句（如「触发退款」），不要用泛化的“关联”。') }}</li>
          <li>{{ $t('命名用业务语言，不要用表名、字段名等系统词。') }}</li>
          <li>{{ $t('建好后点「优化连线」减少跨泳道交叉；拖拽泳道可重排顺序，拖拽节点只动自己。') }}</li>
          <li>{{ $t('节点可以拖到泳道右边界之外：泳道会自动向右拓宽容纳它（被撑大就按撑大的来），后续泳道整体右移、不重叠；自定义缩放过的泳道保持尺寸。') }}</li>
        </ul>
      </section>
      </div>

      <!-- 右栏：实例业务流程（多泳道示意图，与说明内容左右分栏对照阅读） -->
      <div class="flow-guide-examples">
      <!-- 5. 实例业务流程（多泳道示意：泳道列 + 泳道内节点 + 跨泳道流转） -->
      <section class="flow-guide-section">
        <h3><ApartmentOutlined /> {{ $t('实例业务流程') }}</h3>
        <!-- 示例一 -->
        <div class="flow-guide-example">
          <header>{{ $t('示例一 · 电商退货逆向流程（4 个参与者泳道）') }}</header>
          <div class="flow-guide-diagram" style="grid-template-columns: repeat(4, minmax(0, 1fr));">
            <span class="fgl-head" style="grid-column: 1; grid-row: 1;">{{ $t('客户') }}</span>
            <span class="fgl-head" style="grid-column: 2; grid-row: 1;">{{ $t('物流承运方') }}</span>
            <span class="fgl-head" style="grid-column: 3; grid-row: 1;">{{ $t('仓库') }}</span>
            <span class="fgl-head" style="grid-column: 4; grid-row: 1;">{{ $t('财务') }}</span>
            <div class="fgn fgn--startend" style="grid-column: 1; grid-row: 2;">{{ $t('流程开始') }}<em>{{ $t('开始') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 3;">↓</div>
            <div class="fgn fgn--activity" style="grid-column: 1; grid-row: 4;">{{ $t('申请退货') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 5;">↓</div>
            <div class="fgn fgn--gateway" style="grid-column: 1; grid-row: 6;">{{ $t('审核退货申请') }}<em>{{ $t('判断') }}</em></div>
            <div class="fga fga--across" style="grid-column: 1 / 3; grid-row: 7;">{{ $t('通过 ──▶ ｜ 拒绝 → 流程结束') }}</div>
            <div class="fgn fgn--activity" style="grid-column: 2; grid-row: 8;">{{ $t('上门取件') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 2; grid-row: 9;">↓</div>
            <div class="fgn fgn--activity" style="grid-column: 3; grid-row: 10;">{{ $t('收货质检') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 3; grid-row: 11;">↓</div>
            <div class="fgn fgn--gateway" style="grid-column: 3; grid-row: 12;">{{ $t('质检') }}<em>{{ $t('判断') }}</em></div>
            <div class="fga fga--across" style="grid-column: 3 / 5; grid-row: 13;">{{ $t('合格 ──▶ ｜ 不合格 → 退回重发') }}</div>
            <div class="fgn fgn--activity" style="grid-column: 4; grid-row: 14;">{{ $t('退款') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 4; grid-row: 15;">↓</div>
            <div class="fgn fgn--startend" style="grid-column: 4; grid-row: 16;">{{ $t('流程结束') }}<em>{{ $t('结束') }}</em></div>
          </div>
          <div class="flow-guide-example-notes">
            <strong>{{ $t('要点') }}</strong>
            <p>{{ $t('一个开始、一个结束是流程边界；每个参与者一条泳道；判断的出边写条件（通过/拒绝、合格/不合格）；「订单.待退款」等状态挂到所属对象上，不单独建子类。') }}</p>
          </div>
        </div>

        <!-- 示例二 -->
        <div class="flow-guide-example">
          <header>{{ $t('示例二 · 售后处理核心链路（3 个参与者泳道）') }}</header>
          <div class="flow-guide-diagram" style="grid-template-columns: repeat(3, minmax(0, 1fr));">
            <span class="fgl-head" style="grid-column: 1; grid-row: 1;">{{ $t('客服') }}</span>
            <span class="fgl-head" style="grid-column: 2; grid-row: 1;">{{ $t('仓库') }}</span>
            <span class="fgl-head" style="grid-column: 3; grid-row: 1;">{{ $t('财务') }}</span>
            <div class="fgn fgn--startend" style="grid-column: 1; grid-row: 2;">{{ $t('流程开始') }}<em>{{ $t('开始') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 3;">↓</div>
            <div class="fgn fgn--event" style="grid-column: 1; grid-row: 4;">{{ $t('会话进入售后') }}<em>{{ $t('事件') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 5;">↓</div>
            <div class="fgn fgn--gateway" style="grid-column: 1; grid-row: 6;">{{ $t('判定处理方式') }}<em>{{ $t('判断') }}</em></div>
            <div class="fga fga--across" style="grid-column: 1 / 3; grid-row: 7;">{{ $t('换货 ──▶') }}</div>
            <div class="fga fga--across" style="grid-column: 1 / 4; grid-row: 8;">{{ $t('退款 ──▶') }}</div>
            <div class="fgn fgn--activity" style="grid-column: 2; grid-row: 9;">{{ $t('换货出库') }}<em>{{ $t('任务') }}</em></div>
            <div class="fgn fgn--activity" style="grid-column: 3; grid-row: 9;">{{ $t('退款') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 2; grid-row: 10;">↓</div>
            <div class="fga" style="grid-column: 3; grid-row: 10;">↓</div>
            <div class="fgn fgn--activity" style="grid-column: 1; grid-row: 11;">{{ $t('回访确认') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 12;">↓</div>
            <div class="fgn fgn--activity" style="grid-column: 1; grid-row: 13;">{{ $t('关闭工单') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 14;">↓</div>
            <div class="fgn fgn--startend" style="grid-column: 1; grid-row: 15;">{{ $t('流程结束') }}<em>{{ $t('结束') }}</em></div>
          </div>
          <div class="flow-guide-example-notes">
            <strong>{{ $t('要点') }}</strong>
            <p>{{ $t('一个开始、一个结束；会话进入售后是触发事件；判断按处理方式分流到不同泳道，各分支可继续延展（维修走服务商泳道）。') }}</p>
          </div>
        </div>

        <!-- 示例三 -->
        <div class="flow-guide-example">
          <header>{{ $t('示例三 · 订单生命周期（3 个参与者泳道，状态机型）') }}</header>
          <div class="flow-guide-diagram" style="grid-template-columns: repeat(3, minmax(0, 1fr));">
            <span class="fgl-head" style="grid-column: 1; grid-row: 1;">{{ $t('客户') }}</span>
            <span class="fgl-head" style="grid-column: 2; grid-row: 1;">{{ $t('支付系统') }}</span>
            <span class="fgl-head" style="grid-column: 3; grid-row: 1;">{{ $t('物流') }}</span>
            <div class="fgn fgn--startend" style="grid-column: 1; grid-row: 2;">{{ $t('流程开始') }}<em>{{ $t('开始') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 3;">↓</div>
            <div class="fgn fgn--activity" style="grid-column: 1; grid-row: 4;">{{ $t('提交订单') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 5;">↓</div>
            <div class="fgn fgn--activity" style="grid-column: 2; grid-row: 6;">{{ $t('收款') }}<em>{{ $t('任务') }}</em></div>
            <div class="fgn fgn--gateway" style="grid-column: 2; grid-row: 7;">{{ $t('支付超时') }}<em>{{ $t('判断') }}</em></div>
            <div class="fga fga--across" style="grid-column: 1 / 3; grid-row: 8;">{{ $t('◀── 超时') }}</div>
            <div class="fgn fgn--state" style="grid-column: 1; grid-row: 9;">{{ $t('订单.已取消') }}<em>{{ $t('状态') }}</em></div>
            <div class="fga" style="grid-column: 2; grid-row: 10;">{{ $t('↓ 支付成功') }}</div>
            <div class="fgn fgn--activity" style="grid-column: 3; grid-row: 11;">{{ $t('发货') }}<em>{{ $t('任务') }}</em></div>
            <div class="fga fga--across" style="grid-column: 1 / 4; grid-row: 12;">{{ $t('发货完成 ──▶') }}</div>
            <div class="fgn fgn--state" style="grid-column: 1; grid-row: 13;">{{ $t('订单.已完成') }}<em>{{ $t('状态') }}</em></div>
            <div class="fga" style="grid-column: 1; grid-row: 14;">↓</div>
            <div class="fgn fgn--startend" style="grid-column: 1; grid-row: 15;">{{ $t('流程结束') }}<em>{{ $t('结束') }}</em></div>
          </div>
          <div class="flow-guide-example-notes">
            <strong>{{ $t('要点') }}</strong>
            <p>{{ $t('一个开始、一个结束；多个结果（已完成/已取消）都收敛到唯一结束，差异用状态节点表达；「支付超时」同时是事件与判断条件，沉淀为决策规则与对象状态属性。') }}</p>
          </div>
        </div>
      </section>
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import {
  ApartmentOutlined,
  BranchesOutlined,
  PartitionOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'

defineProps({
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])
</script>

<style scoped>
/* 弹框整体左右分栏：左栏 = 说明内容（关系/用法/重要性/建模方法），
   右栏 = 实例业务流程（多泳道示意图），两栏各自滚动 */
.flow-guide {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  gap: 12px;
}
.flow-guide-head {
  grid-column: 1 / -1;
}
.flow-guide-main,
.flow-guide-examples {
  min-height: 0;
  display: grid;
  gap: 10px;
  align-content: start;
  max-height: 68vh;
  overflow-y: auto;
  padding-right: 4px;
}

.flow-guide-head strong {
  color: #0f172a;
  font-size: 16px;
  font-weight: 800;
}
.flow-guide-head p {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.flow-guide-section {
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.flow-guide-section h3 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 8px;
  color: #0f172a;
  font-size: 13px;
  font-weight: 800;
}
.flow-guide-section h3 .anticon { color: #4f46e5; }
.flow-guide-section > p {
  margin: 0 0 8px;
  color: #475569;
  font-size: 12px;
  line-height: 19px;
}

/* 关系链路 */
.flow-guide-chain {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 10px;
  border-radius: 8px;
  background: #f8fafc;
}
.flow-guide-chip {
  padding: 6px 10px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
}
.flow-guide-chip--flow { border: 1px solid #c7d2fe; background: #eef2ff; color: #4338ca; }
.flow-guide-chip--asset { border: 1px solid #bbf7d0; background: #f0fdf4; color: #166534; }
.flow-guide-chip--onto { border: 1px solid #fcd34d; background: #fffbeb; color: #92400e; }
.flow-guide-chip--data { border: 1px solid #a5f3fc; background: #ecfeff; color: #155e75; }
.flow-guide-link {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
  white-space: nowrap;
}
.flow-guide-link::after { content: '→'; color: #94a3b8; }
.flow-guide-backflow {
  margin: 8px 0 0 !important;
  color: #64748b;
}

/* 系统用法列表 */
.flow-guide-list {
  margin: 0;
  padding-left: 18px;
  color: #475569;
  font-size: 12px;
  line-height: 20px;
}
.flow-guide-list li { margin-bottom: 6px; }
.flow-guide-list li:last-child { margin-bottom: 0; }
.flow-guide-list--compact li { margin-bottom: 4px; }

/* 重要性卡片 */
.flow-guide-cards {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.flow-guide-card {
  padding: 10px;
  border-radius: 8px;
  background: #f8fafc;
}
.flow-guide-card strong {
  display: block;
  margin-bottom: 4px;
  color: #0f172a;
  font-size: 12px;
  font-weight: 800;
}
.flow-guide-card p {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

/* 建模方法节点类型 */
.flow-guide-kind-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-bottom: 10px;
}
.flow-guide-kind {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 8px;
  align-items: baseline;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
}
.flow-guide-kind strong { color: #0f172a; font-size: 12px; }
.flow-guide-kind p {
  grid-column: 1 / -1;
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}
.flow-guide-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  align-self: center;
}
.tone-lane { background: #94a3b8; }
.tone-activity { background: #818cf8; }
.tone-gateway { background: #a78bfa; }
.tone-state { background: #f59e0b; }
.tone-event { background: #06b6d4; }
.tone-participant { background: #34d399; }
.tone-startend { background: #a7f3d0; }

/* 业务颗粒度口径：一个流程 = 一个业务目标、一个开始、一个结束 */
.flow-guide-granularity {
  margin-bottom: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f0fdf4;
}
.flow-guide-granularity strong {
  display: block;
  margin-bottom: 4px;
  color: #166534;
  font-size: 12px;
  font-weight: 800;
}
.flow-guide-granularity p {
  margin: 0;
  color: #475569;
  font-size: 11px;
  line-height: 18px;
}

/* 实例业务流程：每张示例卡单列排布（标题 → 多泳道示意图 → 要点），整体位于弹框右栏 */
.flow-guide-example {
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}
.flow-guide-example + .flow-guide-example { margin-top: 8px; }
.flow-guide-example > header {
  margin-bottom: 8px;
  color: #334155;
  font-size: 12px;
  font-weight: 800;
}
.flow-guide-example-notes {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff;
}
.flow-guide-example-notes strong {
  display: block;
  margin-bottom: 4px;
  color: #0f172a;
  font-size: 12px;
  font-weight: 800;
}
.flow-guide-example-notes p {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 18px;
}

/* 多泳道示意图：每列一条泳道（头部参与者 + 列内节点），行间用带标签的箭头表示流转 */
.flow-guide-diagram {
  display: grid;
  gap: 4px 8px;
  align-items: center;
  padding: 8px;
  border-radius: 8px;
  background: #fff;
}
.fgl-head {
  overflow: hidden;
  padding: 3px 6px;
  border: 1px dashed #94a3b8;
  border-radius: 5px;
  background: #e8edf4;
  color: #475569;
  font-size: 10px;
  font-weight: 800;
  text-align: center;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fgn {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  padding: 4px 6px;
  border: 1.5px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #0f172a;
  font-size: 11px;
  font-weight: 700;
  line-height: 15px;
  text-align: center;
}
.fgn em {
  color: #64748b;
  font-size: 9px;
  font-style: normal;
  font-weight: 600;
}
.fgn--startend { border-color: #a7f3d0; border-radius: 999px; background: #f0fdf4; }
.fgn--activity { border-color: #c7d2fe; background: #f7f8ff; }
.fgn--gateway { border-color: #a78bfa; background: #faf5ff; }
.fgn--state { border-color: #fde68a; border-radius: 999px; background: #fffbeb; }
.fgn--event { border-color: #a5f3fc; background: #f0fdff; }
.fga {
  color: #94a3b8;
  font-size: 10px;
  line-height: 14px;
  text-align: center;
  white-space: nowrap;
}
.fga--across {
  color: #64748b;
  font-weight: 600;
}
</style>
