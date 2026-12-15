import { ref } from 'vue'

/**
 * 后台任务跨组件共享状态：顶栏「后台任务」区块与工作台进度弹框互通。
 *
 * - 顶栏弹层点「打开」时写入待打开任务；
 * - ProjectWorkbench 监听后打开对应进度弹框并消费；
 * - 若当前不在工作台路由，顶栏先跳转到工作台再写入，工作台挂载时消费。
 */

export const pendingOnboardingTask = ref({
  jobId: '',
  datasourceName: '',
  token: 0,
})

// 文件接入弹框当前是否正处在「等待决策」模式（用户在逐个确认多文件接入计划）。
// 后台任务轮询检测到新任务进入 awaiting_decision 时，若弹框已在决策中，就不再
// 重复打开弹框（由弹框自己刷新待确认队列并切换），避免多文件解析有先后的竞态
// 导致弹框被反复覆盖重开、丢失正在编辑的那份接入计划。
export const onboardingDecisionActive = ref(false)
export function requestOpenOnboardingTask(jobId, datasourceName = '') {
  pendingOnboardingTask.value = {
    jobId: String(jobId || ''),
    datasourceName: String(datasourceName || ''),
    token: (pendingOnboardingTask.value.token || 0) + 1,
  }
}

export function consumeOnboardingTask() {
  const payload = { ...pendingOnboardingTask.value }
  pendingOnboardingTask.value = { jobId: '', datasourceName: '', token: 0 }
  return payload
}
