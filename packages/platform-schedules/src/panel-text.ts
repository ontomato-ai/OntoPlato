import runTextEn from "../resources/schedule-run-lang/en.json";
import runTextZhCn from "../resources/schedule-run-lang/zh-CN.json";
import runTextZhTw from "../resources/schedule-run-lang/zh-TW.json";
import runTextJa from "../resources/schedule-run-lang/ja.json";
import runTextAr from "../resources/schedule-run-lang/ar.json";
import runTextFr from "../resources/schedule-run-lang/fr.json";
import runTextDe from "../resources/schedule-run-lang/de.json";
import runTextIt from "../resources/schedule-run-lang/it.json";
import type { PlatformSchedulePauseReason, PlatformTaskFrequency } from "@ontomato/contracts/platform-schedules";
import type { ZodFieldRule } from "@ontomato/contracts/zod-field-rules";
import { weekdayName } from "./frequency";

/** The owner supplies the same field labels to the direct panel and to the frame. */
export function scheduledTaskFieldLabels(translate: (key: string) => string) {
  return {
    application: translate("platformSchedules.form.app"),
    settings: translate("platformSchedules.panelFields.settings"),
    state: translate("platformSchedules.panelFields.state"),
    nextRun: translate("platformSchedules.panelFields.nextRun"),
    lastRun: translate("platformSchedules.panelFields.lastRun"),
  };
}

export interface ScheduledTaskPanelText {
  loadFailed: string;
  form: Record<
    | "app"
    | "appUnknown"
    | "targetUnavailable"
    | "serviceZone"
    | "taskZone"
    | "content"
    | "noFields"
    | "after"
    | "notifyPlaceholder"
    | "formChanged",
    string
  >;
  /** One message per contract validation rule, with its limits as {min} and {max}. */
  validation: Record<ZodFieldRule, string>;
  definitionStatus: { PENDING_REVIEW: string; PUBLISHED: string; UNUSED: string };
  action: { runNow: string };
  card: { viewResult: string; viewEarlierResult: string; noResult: string };
  notice: { applicationsFailed: string; applicationsMissing: string; noApplication: string };
  duration: { took: string; seconds: string; minutes: string; hours: string };
  panelFields: {
    settings: string; state: string; nextRun: string; lastRun: string; lastRunAt: string; lastRunSummary: string;
    latestResultPath: string; resultStateLabel: string; pauseReason: string;
    stateOn: string; stateOff: string; statePaused: string;
    targetName: string; definitionStatus: string; version: string; executorId: string; coauthorIds: string; reviewedBy: string;
  };
  runError: Record<
    | "credential_invalid"
    | "creator_unavailable"
    | "permission_denied"
    | "target_unavailable"
    | "definition_changed"
    | "application_unavailable"
    | "dependency_unavailable"
    | "start_failed"
    | "run_failed"
    | "cancelled"
    | "interrupted"
    | "autotest_busy"
    | "prior_run_active"
    | "legacy_failure",
    string
  >;
  pauseGuidance: Record<PlatformSchedulePauseReason, string>;
  frequency: { every: Record<"minute" | "hour" | "day", string>; daily: string; weekly: string; monthly: string; cron: string };
  panelErrors: { revisionConflict: string };
  panelSettings: {
    title: string; description: string; targetKind: string; appId: string; targetId: string;
    frequency: string; timeZone: string; notifyEmail: string;
    executorId: string; executorHelp: string; coauthorIds: string; coauthorHelp: string;
    enabled: string; createEnabledHelp: string;
    parameters: string; runStartParameters: string; runStartParametersHelp: string;
    inputs: string; requester: string; requesterHelp: string; goalText: string;
  };
  panelManagement: {
    save: string; create: string; setEnabled: string; setStatus: string; enabled: string; disabled: string;
    delete: string; deleteImpact: string; deleted: string;
  };
  panelRunStarted: string;
  runStatus: { running: string; completed: string; workflowStarted: string; failed: string; skipped: string; cancelled: string };
}

/** Exposes the same owner messages in the Node locale pack's flat format. */
export function scheduledTaskPanelMessages(text: ScheduledTaskPanelText): Record<string, string> {
  return {
    "platformSchedules.loadFailed": text.loadFailed,
    ...Object.fromEntries(Object.entries(text.form).map(([key, value]) => [`platformSchedules.form.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.validation).map(([key, value]) => [`platformSchedules.validation.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.definitionStatus).map(([key, value]) => [`platformSchedules.definitionStatus.${key}`, value])),
    "platformSchedules.action.runNow": text.action.runNow,
    ...Object.fromEntries(Object.entries(text.card).map(([key, value]) => [`platformSchedules.card.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.notice).map(([key, value]) => [`platformSchedules.notice.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.duration).map(([key, value]) => [`platformSchedules.duration.${key}`, value])),
    "platformSchedules.panelRunStarted": text.panelRunStarted,
    "platformSchedules.panelErrors.revisionConflict": text.panelErrors.revisionConflict,
    ...Object.fromEntries(Object.entries(text.frequency.every).map(([key, value]) => [`platformSchedules.frequency.every.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.frequency).filter(([key]) => key !== "every")
      .map(([key, value]) => [`platformSchedules.frequency.${key}`, String(value)])),
    ...Object.fromEntries(Object.entries(text.panelSettings).map(([key, value]) => [`platformSchedules.panelSettings.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.panelManagement).map(([key, value]) => [`platformSchedules.panelManagement.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.panelFields).map(([key, value]) => [`platformSchedules.panelFields.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.runError).map(([key, value]) => [`platformSchedules.runError.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.pauseGuidance).map(([key, value]) => [`platformSchedules.pauseGuidance.${key}`, value])),
    ...Object.fromEntries(Object.entries(text.runStatus).map(([key, value]) => [`platformSchedules.runStatus.${key}`, value])),
  };
}

export const scheduledTaskPanelTextEn = {
  loadFailed: "Couldn't load the scheduled tasks.",
  form: {
    app: "Application",
    appUnknown: "Not installed",
    targetUnavailable: "Unavailable",
    serviceZone: "In the service's time zone ({zone}).",
    taskZone: "In this task's time zone ({zone}).",
    content: "What {app} gets",
    noFields: "This application needs nothing more.",
    after: "After it runs",
    notifyPlaceholder: "Optional. One message after each run, success or failure.",
    formChanged: "The application's form changed since you opened it and has been replaced; check the fields and save again.",
  },
  validation: {
    required: "This field is required.",
    minLength: "Must be at least {min} characters.",
    maxLength: "Must be at most {max} characters.",
    minItems: "Select at least {min} items.",
    maxItems: "Select at most {max} items.",
    minNumber: "Must be at least {min}.",
    gtNumber: "Must be greater than {min}.",
    maxNumber: "Must be at most {max}.",
    ltNumber: "Must be less than {max}.",
    invalidInteger: "Enter a whole number.",
    invalidNumber: "Enter a valid number.",
    invalidBoolean: "Choose yes or no.",
    invalidArray: "Enter a list.",
    invalidObject: "Enter an object.",
    invalidUrl: "Enter a valid URL.",
    invalidEmail: "Enter a valid email address.",
    invalidOption: "Select a valid option.",
    invalidFormat: "Invalid format.",
  },
  definitionStatus: {
    PENDING_REVIEW: "Pending review",
    PUBLISHED: "Published",
    UNUSED: "Unused",
  },
  action: { runNow: "Run now" },
  card: {
    viewResult: runTextEn.card.viewResult,
    viewEarlierResult: "View earlier result",
    noResult: "No result yet",
  },
  notice: {
    applicationsFailed: "The applications that can run on a schedule could not be read, so new tasks are unavailable for now.",
    applicationsMissing:
      "This page has no name for the application {ids} the service declares, so new tasks are switched off. Ask an administrator to check the installation.",
    noApplication: "No target is available to schedule for you right now.",
  },
  duration: { ...runTextEn.duration, took: "Took {time}" },
  panelFields: {
    settings: "Settings", state: "Status", nextRun: "Next run", lastRun: "Last run",
    lastRunAt: "Last run time", lastRunSummary: "Last run summary", latestResultPath: "Latest result",
    resultStateLabel: "Result",
    pauseReason: "Pause reason",
    stateOn: "On", stateOff: "Switched off", statePaused: "Paused",
    targetName: "Target", definitionStatus: "Definition status", version: "Version",
    executorId: "Executor", coauthorIds: "Co-authors", reviewedBy: "Last published by",
  },
  runError: runTextEn.runError,
  pauseGuidance: {
    creator_unavailable: "Resumes automatically when the executor is an active domain member again, or edit the trigger to choose another executor.",
    application_unavailable: "Resumes automatically when the application becomes available in this domain again; stays paused while uninstalled.",
    permission_denied: "Restore the executor's required permissions, or edit the trigger to change the executor and save to resume.",
    target_unavailable: "Ensure the target is published and available, or edit the trigger to choose a valid target and save to resume.",
    definition_changed: "Click “Check and save” to review the updated fields or executor and resume.",
  },
  frequency: {
    every: {
      minute: "Every minute | Every {n} minutes",
      hour: "Every hour | Every {n} hours",
      day: "Every day | Every {n} days",
    },
    daily: "Every day at {time}",
    weekly: "Every {weekday} at {time}",
    monthly: "Day {day} of every month at {time}",
    cron: "Cron {expression}",
  },
  panelErrors: {
    revisionConflict: "This task changed. Reload it before editing.",
  },
  panelSettings: {
    title: "Title",
    description: "Description",
    targetKind: "Target type",
    appId: "Application",
    targetId: "Target",
    frequency: "Frequency",
    timeZone: "Time zone",
    notifyEmail: "Notification email",
    executorId: "Scheduled run identity",
    executorHelp: "Scheduled runs use this member’s permissions and background credential. Leave blank to use the creator.",
    coauthorIds: "Co-authors",
    coauthorHelp: "Co-authors can view, edit, and run the task. Run now uses the person who clicks it. Publishing and enabling require separate permission.",
    enabled: "Run on schedule",
    createEnabledHelp: "Publish and enable scheduled runs immediately; turn off to save as pending review.",
    parameters: "Action parameters (JSON)",
    runStartParameters: "Run-start time parameters",
    runStartParametersHelp: "Time parameters filled automatically with the run start timestamp.",
    inputs: "Workflow inputs (JSON)",
    requester: "Requester",
    requesterHelp: "Login code of the workflow requester for scheduled runs. Leave empty to use the executor; manual runs always use the current user.",
    goalText: "Goal",
  },
  panelManagement: {
    save: "Save task", create: "Create task", setEnabled: "Change task status", setStatus: "Change status",
    enabled: "The task was switched on.", disabled: "The task was switched off.",
    delete: "Delete task",
    deleteImpact: "This deletes the task and its execution history.",
    deleted: "Task “{name}” deleted",
  },
  panelRunStarted: "The run has started.",
  runStatus: runTextEn.runStatus,
} satisfies ScheduledTaskPanelText;

export const scheduledTaskPanelTextZhCn = {
  loadFailed: "定时任务列表加载失败。",
  form: {
    app: "应用",
    appUnknown: "未安装",
    targetUnavailable: "不可用",
    serviceZone: "按服务时区（{zone}）。",
    taskZone: "按这个任务的时区（{zone}）。",
    content: "交给{app}的内容",
    noFields: "这个应用不需要再填别的。",
    after: "跑完以后",
    notifyPlaceholder: "选填。跑完发一封信，成功、失败都发",
    formChanged: "打开期间应用表单已变更，请重新加载表单核对后再保存。",
  },
  validation: {
    required: "此项必填。",
    minLength: "至少 {min} 个字符。",
    maxLength: "最多 {max} 个字符。",
    minItems: "至少选择 {min} 项。",
    maxItems: "最多选择 {max} 项。",
    minNumber: "不能小于 {min}。",
    gtNumber: "必须大于 {min}。",
    maxNumber: "不能大于 {max}。",
    ltNumber: "必须小于 {max}。",
    invalidInteger: "请输入整数。",
    invalidNumber: "请输入有效数字。",
    invalidBoolean: "请选择是或否。",
    invalidArray: "请填写列表。",
    invalidObject: "请填写对象。",
    invalidUrl: "请输入有效的网址。",
    invalidEmail: "请输入有效的邮箱地址。",
    invalidOption: "请选择有效选项。",
    invalidFormat: "格式不正确。",
  },
  definitionStatus: {
    PENDING_REVIEW: "待审核",
    PUBLISHED: "已发布",
    UNUSED: "未使用",
  },
  action: { runNow: "立即运行" },
  card: {
    viewResult: runTextZhCn.card.viewResult,
    viewEarlierResult: "查看上一次结果",
    noResult: "没有结果",
  },
  notice: {
    applicationsFailed: "未能读取可定时的应用列表，暂时无法新建任务。",
    applicationsMissing: "页面缺少服务声明的应用 {ids} 名称，已暂停新建任务，请联系管理员检查安装配置。",
    noApplication: "当前没有可为您定时运行的目标。",
  },
  duration: { ...runTextZhCn.duration, took: "耗时 {time}" },
  panelFields: {
    settings: "配置", state: "状态", nextRun: "下次运行", lastRun: "上次运行",
    lastRunAt: "上次运行时间", lastRunSummary: "上次运行摘要", latestResultPath: "最近结果",
    resultStateLabel: "执行结果",
    pauseReason: "暂停原因",
    stateOn: "已启用", stateOff: "已停用", statePaused: "已暂停",
    targetName: "目标", definitionStatus: "定义状态", version: "版本",
    executorId: "执行主体", coauthorIds: "协作者", reviewedBy: "最近发布人",
  },
  runError: runTextZhCn.runError,
  pauseGuidance: {
    creator_unavailable: "执行人恢复有效成员身份后将自动恢复；也可编辑任务更换执行人。",
    application_unavailable: "应用在本域重新可用后将自动恢复；如应用已卸载，任务将保持暂停。",
    permission_denied: "请恢复执行人所需权限，或编辑任务更换执行人并保存后恢复。",
    target_unavailable: "请确认目标已发布且可用，或编辑任务重新选择目标并保存后恢复。",
    definition_changed: "请点击“核对并保存”，确认最新表单内容或执行人后恢复。",
  },
  frequency: {
    every: {
      minute: "每分钟 | 每 {n} 分钟",
      hour: "每小时 | 每 {n} 小时",
      day: "每天 | 每 {n} 天",
    },
    daily: "每天 {time}",
    weekly: "每{weekday} {time}",
    monthly: "每月 {day} 日 {time}",
    cron: "Cron {expression}",
  },
  panelErrors: {
    revisionConflict: "任务已变更，请重新加载后再编辑。",
  },
  panelSettings: {
    title: "标题",
    description: "描述",
    targetKind: "目标类型",
    appId: "应用",
    targetId: "目标",
    frequency: "频率",
    timeZone: "时区",
    notifyEmail: "通知邮箱",
    executorId: "定时执行身份",
    executorHelp: "定时运行使用该成员的权限和后台凭证。留空时使用创建人身份。",
    coauthorIds: "协作者",
    coauthorHelp: "协作者可查看、编辑任务，也可用自己的身份立即运行。发布和启用需要相应权限。",
    enabled: "启用定时",
    createEnabledHelp: "开启后立即发布并按计划运行；关闭则保存为待审核状态。",
    parameters: "动作参数（JSON）",
    runStartParameters: "运行开始时间参数",
    runStartParametersHelp: "每次运行开始时自动填入当前运行时间的时间参数。",
    inputs: "流程输入（JSON）",
    requester: "发起人",
    requesterHelp: "定时运行流程时使用的发起人登录名。留空则使用执行主体；手动立即运行时始终使用当前用户。",
    goalText: "流程目标",
  },
  panelManagement: {
    save: "保存任务", create: "新建任务", setEnabled: "更改任务状态", setStatus: "修改状态",
    enabled: "已启用任务。", disabled: "已停用任务。",
    delete: "删除任务",
    deleteImpact: "将删除任务和它的执行记录。",
    deleted: "任务「{name}」已删除",
  },
  panelRunStarted: "已开始运行。",
  runStatus: runTextZhCn.runStatus,
} satisfies ScheduledTaskPanelText;

/** Formats the owner's frequency for a reader using the same wording as the scheduled-task form. */
export function scheduledTaskFrequencyText(
  value: PlatformTaskFrequency, locale: string, translate: (key: string, values?: Record<string, string | number>) => string,
): string {
  switch (value.kind) {
    case "interval": {
      const forms = translate(`platformSchedules.frequency.every.${value.unit}`, { n: value.every }).split("|");
      return (forms[value.every === 1 ? 0 : forms.length - 1] ?? forms[0]!).trim();
    }
    case "daily": return translate("platformSchedules.frequency.daily", { time: value.time });
    case "weekly": return translate("platformSchedules.frequency.weekly", { weekday: weekdayName(value.weekday, locale), time: value.time });
    case "monthly": return translate("platformSchedules.frequency.monthly", { day: value.day, time: value.time });
    case "cron": return translate("platformSchedules.frequency.cron", { expression: value.expression });
    case "event": return locale.toLowerCase().startsWith("zh") ? "事件触发" : "Event-driven";
  }
}

export const scheduledTaskPanelText = {
  "zh-CN": scheduledTaskPanelTextZhCn,
  "zh-TW": {
    loadFailed: "排程任務列表載入失敗。",
    form: {
      app: "應用",
      appUnknown: "未安裝",
      targetUnavailable: "不可用",
      serviceZone: "依服務時區（{zone}）。",
      taskZone: "依這個任務的時區（{zone}）。",
      content: "交給{app}的內容",
      noFields: "這個應用不需要再填別的。",
      after: "跑完以後",
      notifyPlaceholder: "選填。跑完寄一封信，成功、失敗都寄",
      formChanged: "開啟期間應用表單已變更，請重新載入表單核對後再儲存。",
    },
    validation: {
      required: "此項必填。",
      minLength: "至少 {min} 個字元。",
      maxLength: "最多 {max} 個字元。",
      minItems: "至少選擇 {min} 項。",
      maxItems: "最多選擇 {max} 項。",
      minNumber: "不能小於 {min}。",
      gtNumber: "必須大於 {min}。",
      maxNumber: "不能大於 {max}。",
      ltNumber: "必須小於 {max}。",
      invalidInteger: "請輸入整數。",
      invalidNumber: "請輸入有效數字。",
      invalidBoolean: "請選擇是或否。",
      invalidArray: "請填寫清單。",
      invalidObject: "請填寫物件。",
      invalidUrl: "請輸入有效的網址。",
      invalidEmail: "請輸入有效的電子郵件地址。",
      invalidOption: "請選擇有效選項。",
      invalidFormat: "格式不正確。",
    },
    definitionStatus: {
      PENDING_REVIEW: "待審核",
      PUBLISHED: "已發佈",
      UNUSED: "未使用",
    },
    action: { runNow: "立即執行" },
    card: {
      viewResult: runTextZhTw.card.viewResult,
      viewEarlierResult: "檢視上一次結果",
      noResult: "沒有結果",
    },
    notice: {
      applicationsFailed: "未能讀取可排程的應用列表，暫時無法新增任務。",
      applicationsMissing: "頁面缺少服務宣告的應用 {ids} 名稱，已暫停新增任務，請聯絡管理員檢查安裝設定。",
      noApplication: "目前沒有可為您排程執行的目標。",
    },
    duration: { ...runTextZhTw.duration, took: "耗時 {time}" },
    panelFields: {
      settings: "設定", state: "狀態", nextRun: "下次執行", lastRun: "上次執行",
      lastRunAt: "上次執行時間", lastRunSummary: "上次執行摘要", latestResultPath: "最近結果",
      resultStateLabel: "執行結果",
      pauseReason: "暫停原因",
      stateOn: "已啟用", stateOff: "已停用", statePaused: "已暫停",
      targetName: "目標", definitionStatus: "定義狀態", version: "版本",
      executorId: "執行主體", coauthorIds: "協作者", reviewedBy: "最近發布者",
    },
    runError: runTextZhTw.runError,
    pauseGuidance: {
      creator_unavailable: "執行人恢復有效成員身分後將自動恢復；也可編輯任務更換執行人。",
      application_unavailable: "應用在本域重新可用後將自動恢復；若應用已解除安裝，任務將保持暫停。",
      permission_denied: "請恢復執行人所需權限，或編輯任務更換執行人並儲存後恢復。",
      target_unavailable: "請確認目標已發布且可用，或編輯任務重新選擇目標並儲存後恢復。",
      definition_changed: "請點擊「核對並儲存」，確認最新表單內容或執行人後恢復。",
    },
    frequency: {
      every: {
        minute: "每分鐘 | 每 {n} 分鐘",
        hour: "每小時 | 每 {n} 小時",
        day: "每天 | 每 {n} 天",
      },
      daily: "每天 {time}",
      weekly: "每{weekday} {time}",
      monthly: "每月 {day} 日 {time}",
      cron: "Cron {expression}",
    },
    panelErrors: {
      revisionConflict: "任務已變更，請重新載入後再編輯。",
    },
    panelSettings: {
      title: "標題",
      description: "描述",
      targetKind: "目標類型",
      appId: "應用",
      targetId: "目標",
      frequency: "頻率",
      timeZone: "時區",
      notifyEmail: "通知信箱",
      executorId: "排程執行身分",
      executorHelp: "排程執行會使用此成員的權限與背景憑證。留空時使用建立者身分。",
      coauthorIds: "協作者",
      coauthorHelp: "協作者可檢視、編輯任務，並以自己的身分立即執行。發布及啟用需要相應權限。",
      enabled: "啟用排程",
      createEnabledHelp: "開啟後立即發布並依排程執行；關閉則儲存為待審核狀態。",
      parameters: "動作參數（JSON）",
      runStartParameters: "執行開始時間參數",
      runStartParametersHelp: "每次執行開始時自動填入目前執行時間的時間參數。",
      inputs: "流程輸入（JSON）",
      requester: "發起人",
      requesterHelp: "排程執行流程時使用的發起人登入名稱。留空則使用執行主體；手動立即執行時始終使用目前使用者。",
      goalText: "流程目標",
    },
    panelManagement: {
      save: "儲存任務", create: "新增任務", setEnabled: "變更任務狀態", setStatus: "變更狀態",
      enabled: "已啟用任務。", disabled: "已停用任務。",
      delete: "刪除任務",
      deleteImpact: "將刪除任務及其執行記錄。",
      deleted: "任務「{name}」已刪除",
    },
    panelRunStarted: "已開始執行。",
    runStatus: runTextZhTw.runStatus,
  },
  "ja": {
    loadFailed: "スケジュールタスクを読み込めませんでした。",
    form: {
      app: "アプリ",
      appUnknown: "未インストール",
      targetUnavailable: "利用不可",
      serviceZone: "サービスのタイムゾーン（{zone}）で実行します。",
      taskZone: "このタスクのタイムゾーン（{zone}）で実行します。",
      content: "{app}に渡す内容",
      noFields: "このアプリでは追加の入力は不要です。",
      after: "実行後",
      notifyPlaceholder: "任意。実行のたびに、成功・失敗にかかわらずメールを送ります",
      formChanged: "画面を開いている間にアプリのフォームが変更されました。最新のフォームを読み込んで内容を確認してから再度保存してください。",
    },
    validation: {
      required: "この項目は必須です。",
      minLength: "{min} 文字以上で入力してください。",
      maxLength: "{max} 文字以内で入力してください。",
      minItems: "{min} 件以上選択してください。",
      maxItems: "{max} 件以下にしてください。",
      minNumber: "{min} 以上にしてください。",
      gtNumber: "{min} より大きい値にしてください。",
      maxNumber: "{max} 以下にしてください。",
      ltNumber: "{max} 未満にしてください。",
      invalidInteger: "整数を入力してください。",
      invalidNumber: "有効な数値を入力してください。",
      invalidBoolean: "はいまたはいいえを選択してください。",
      invalidArray: "リストを入力してください。",
      invalidObject: "オブジェクトを入力してください。",
      invalidUrl: "有効な URL を入力してください。",
      invalidEmail: "有効なメールアドレスを入力してください。",
      invalidOption: "有効な選択肢を選んでください。",
      invalidFormat: "形式が正しくありません。",
    },
    definitionStatus: {
      PENDING_REVIEW: "レビュー待ち",
      PUBLISHED: "公開済み",
      UNUSED: "未使用",
    },
    action: { runNow: "今すぐ実行" },
    card: {
      viewResult: runTextJa.card.viewResult,
      viewEarlierResult: "前回の結果を表示",
      noResult: "結果なし",
    },
    notice: {
      applicationsFailed: "スケジュール実行可能なアプリ一覧を読み込めないため、現在は新規作成できません。",
      applicationsMissing: "サービスが宣言したアプリ {ids} の名称がページにないため、新規作成を停止しています。管理者にインストール設定の確認を依頼してください。",
      noApplication: "現在、スケジュール実行できる対象がありません。",
    },
    duration: { ...runTextJa.duration, took: "所要 {time}" },
    panelFields: {
      settings: "設定", state: "状態", nextRun: "次回の実行", lastRun: "前回の実行",
      lastRunAt: "前回の実行時刻", lastRunSummary: "前回の実行の概要", latestResultPath: "最新の結果",
      resultStateLabel: "実行結果",
      pauseReason: "一時停止の理由",
      stateOn: "有効", stateOff: "停止中", statePaused: "一時停止中",
      targetName: "対象", definitionStatus: "定義ステータス", version: "バージョン",
      executorId: "実行主体", coauthorIds: "共同作成者", reviewedBy: "最終公開者",
    },
    runError: runTextJa.runError,
    pauseGuidance: {
      creator_unavailable: "実行主体が再び有効なメンバーになると自動再開します。タスクを編集して実行主体を変更することもできます。",
      application_unavailable: "アプリがこのドメインで再び利用可能になると自動再開します。アンインストール済みの間は一時停止のままです。",
      permission_denied: "実行主体に必要な権限を回復するか、タスクを編集して実行主体を変更し保存すると再開します。",
      target_unavailable: "実行対象が公開・利用可能か確認するか、タスクを編集して有効な対象を選び直し保存すると再開します。",
      definition_changed: "「確認して保存」をクリックし、変更された項目や実行主体を確認して再開してください。",
    },
    frequency: {
      every: {
        minute: "毎分 | {n} 分ごと",
        hour: "毎時 | {n} 時間ごと",
        day: "毎日 | {n} 日ごと",
      },
      daily: "毎日 {time}",
      weekly: "毎週{weekday} {time}",
      monthly: "毎月 {day} 日 {time}",
      cron: "Cron {expression}",
    },
    panelErrors: {
      revisionConflict: "タスクが変更されました。再読み込みしてから編集してください。",
    },
    panelSettings: {
      title: "タイトル",
      description: "説明",
      targetKind: "対象種別",
      appId: "アプリケーション",
      targetId: "対象",
      frequency: "頻度",
      timeZone: "タイムゾーン",
      notifyEmail: "通知メール",
      executorId: "スケジュール実行ユーザー",
      executorHelp: "定期実行にはこのメンバーの権限とバックグラウンド認証情報が使われます。空欄の場合は作成者が使われます。",
      coauthorIds: "共同作成者",
      coauthorHelp: "共同作成者はタスクを表示・編集し、自分の権限で今すぐ実行できます。公開と有効化には別途権限が必要です。",
      enabled: "定期実行を有効化",
      createEnabledHelp: "オンにすると直ちに公開してスケジュール実行を開始します。オフにするとレビュー待ちとして保存します。",
      parameters: "アクションパラメータ (JSON)",
      runStartParameters: "実行開始時刻パラメータ",
      runStartParametersHelp: "各実行の開始時刻が自動的に設定される時間パラメータ。",
      inputs: "ワークフロー入力 (JSON)",
      requester: "起案者",
      requesterHelp: "スケジュール実行時のワークフロー起案者ログイン名。空欄時は実行主体を使用します。手動の即時実行では常に現在のユーザーが使われます。",
      goalText: "目標",
    },
    panelManagement: {
      save: "タスクを保存", create: "タスクを作成", setEnabled: "タスクの状態を変更", setStatus: "ステータスを変更",
      enabled: "タスクを有効にしました。", disabled: "タスクを停止しました。",
      delete: "タスクを削除",
      deleteImpact: "タスクと実行履歴を削除します。",
      deleted: "タスク「{name}」を削除しました",
    },
    panelRunStarted: "実行を開始しました。",
    runStatus: runTextJa.runStatus,
  },
  "ar": {
    loadFailed: "تعذّر تحميل المهام المجدولة.",
    form: {
      app: "التطبيق",
      appUnknown: "غير مثبّت",
      targetUnavailable: "غير متاح",
      serviceZone: "وفق المنطقة الزمنية للخدمة ({zone}).",
      taskZone: "وفق المنطقة الزمنية لهذه المهمة ({zone}).",
      content: "ما يتلقاه {app}",
      noFields: "لا يحتاج هذا التطبيق إلى شيء آخر.",
      after: "بعد التشغيل",
      notifyPlaceholder: "اختياري. رسالة بعد كل تشغيل، سواء نجح أم فشل.",
      formChanged: "تغيّر نموذج التطبيق منذ فتحه وتم استبداله؛ راجع الحقول ثم احفظ مرة أخرى.",
    },
    validation: {
      required: "هذا الحقل مطلوب.",
      minLength: "يجب أن يحتوي على {min} أحرف على الأقل.",
      maxLength: "يجب ألا يتجاوز {max} حرفًا.",
      minItems: "اختر {min} عناصر على الأقل.",
      maxItems: "اختر {max} عناصر على الأكثر.",
      minNumber: "يجب أن يكون {min} على الأقل.",
      gtNumber: "يجب أن يكون أكبر من {min}.",
      maxNumber: "يجب ألا يتجاوز {max}.",
      ltNumber: "يجب أن يكون أقل من {max}.",
      invalidInteger: "أدخل عددًا صحيحًا.",
      invalidNumber: "أدخل رقمًا صالحًا.",
      invalidBoolean: "اختر نعم أو لا.",
      invalidArray: "أدخل قائمة.",
      invalidObject: "أدخل كائنًا.",
      invalidUrl: "أدخل عنوان URL صالحًا.",
      invalidEmail: "أدخل عنوان بريد إلكتروني صالحًا.",
      invalidOption: "اختر خيارًا صالحًا.",
      invalidFormat: "التنسيق غير صالح.",
    },
    definitionStatus: {
      PENDING_REVIEW: "قيد المراجعة",
      PUBLISHED: "منشور",
      UNUSED: "غير مستخدم",
    },
    action: { runNow: "تشغيل الآن" },
    card: {
      viewResult: runTextAr.card.viewResult,
      viewEarlierResult: "عرض النتيجة السابقة",
      noResult: "لا توجد نتيجة بعد",
    },
    notice: {
      applicationsFailed: "تعذّر قراءة التطبيقات القابلة للجدولة، لذا فإن إنشاء مهام جديدة غير متاح مؤقتًا.",
      applicationsMissing: "تفتقر هذه الصفحة إلى اسم للتطبيق {ids} الذي تعلنه الخدمة، لذا تم إيقاف إنشاء المهام الجديدة. اطلب من المسؤول التحقق من التثبيت.",
      noApplication: "لا يوجد هدف متاح لك للتشغيل وفق جدول حاليًا.",
    },
    duration: { ...runTextAr.duration, took: "استغرق {time}" },
    panelFields: {
      settings: "الإعدادات", state: "الحالة", nextRun: "التشغيل التالي", lastRun: "آخر تشغيل",
      lastRunAt: "وقت آخر تشغيل", lastRunSummary: "ملخص آخر تشغيل", latestResultPath: "أحدث نتيجة",
      resultStateLabel: "النتيجة",
      pauseReason: "سبب الإيقاف المؤقت",
      stateOn: "قيد التفعيل", stateOff: "متوقف", statePaused: "موقوف مؤقتًا",
      targetName: "الهدف", definitionStatus: "حالة التعريف", version: "الإصدار",
      executorId: "المنفّذ", coauthorIds: "المشاركون في التأليف", reviewedBy: "آخر من نشره",
    },
    runError: runTextAr.runError,
    pauseGuidance: {
      creator_unavailable: "تُستأنف تلقائيًا عندما يصبح المنفّذ عضوًا نشطًا في النطاق مجددًا، أو عدّل المهمة لاختيار منفّذ آخر.",
      application_unavailable: "تُستأنف تلقائيًا عندما يصبح التطبيق متاحًا في هذا النطاق مجددًا؛ وتبقى متوقفة مؤقتًا ما دام غير مثبّت.",
      permission_denied: "أعِد الصلاحيات المطلوبة للمنفّذ، أو عدّل المهمة لتغيير المنفّذ ثم احفظ للاستئناف.",
      target_unavailable: "تحقّق من أن الهدف منشور ومتاح، أو عدّل المهمة لاختيار هدف صالح ثم احفظ للاستئناف.",
      definition_changed: "انقر على «مراجعة وحفظ» للتحقّق من الحقول أو المنفّذ واستئناف التشغيل.",
    },
    frequency: {
      every: {
        minute: "كل دقيقة | كل {n} دقائق",
        hour: "كل ساعة | كل {n} ساعات",
        day: "كل يوم | كل {n} أيام",
      },
      daily: "كل يوم الساعة {time}",
      weekly: "كل {weekday} الساعة {time}",
      monthly: "اليوم {day} من كل شهر الساعة {time}",
      cron: "Cron {expression}",
    },
    panelErrors: {
      revisionConflict: "تغيّرت المهمة. أعد تحميلها قبل التعديل.",
    },
    panelSettings: {
      title: "العنوان",
      description: "الوصف",
      targetKind: "نوع الهدف",
      appId: "التطبيق",
      targetId: "الهدف",
      frequency: "التكرار",
      timeZone: "المنطقة الزمنية",
      notifyEmail: "البريد الإلكتروني للإشعارات",
      executorId: "هوية التشغيل المجدول",
      executorHelp: "تستخدم عمليات التشغيل المجدولة صلاحيات هذا العضو وبيانات اعتماده في الخلفية. اترك الحقل فارغًا لاستخدام هوية المنشئ.",
      coauthorIds: "المشاركون في التأليف",
      coauthorHelp: "يمكن للمشاركين عرض المهمة وتعديلها وتشغيلها فورًا بهويتهم الخاصة. يتطلب النشر والتفعيل صلاحيات منفصلة.",
      enabled: "التشغيل وفق الجدول",
      createEnabledHelp: "انشر وفعّل التشغيل المجدول فورًا؛ أوقفه للحفظ بحالة قيد المراجعة.",
      parameters: "معلمات الإجراء (JSON)",
      runStartParameters: "معلمات وقت بدء التشغيل",
      runStartParametersHelp: "معلمات زمنية تُملأ تلقائيًا بوقت بدء كل تشغيل.",
      inputs: "مدخلات سير العمل (JSON)",
      requester: "مقدّم الطلب",
      requesterHelp: "معرّف تسجيل الدخول لمقدّم طلب سير العمل عند التشغيل المجدول. اتركه فارغًا لاستخدام المنفّذ؛ يستخدم التشغيل اليدوي المستخدم الحالي دائمًا.",
      goalText: "الهدف",
    },
    panelManagement: {
      save: "حفظ المهمة", create: "إنشاء مهمة", setEnabled: "تغيير حالة المهمة", setStatus: "تغيير الحالة",
      enabled: "تم تفعيل المهمة.", disabled: "تم إيقاف المهمة.",
      delete: "حذف المهمة",
      deleteImpact: "سيُحذفُ كلٌّ من المهمة وسجل تنفيذها.",
      deleted: "تم حذف المهمة «{name}»",
    },
    panelRunStarted: "بدأ التشغيل.",
    runStatus: runTextAr.runStatus,
  },
  "fr": {
    loadFailed: "Impossible de charger les tâches planifiées.",
    form: {
      app: "Application",
      appUnknown: "Non installée",
      targetUnavailable: "Indisponible",
      serviceZone: "Dans le fuseau horaire du service ({zone}).",
      taskZone: "Dans le fuseau horaire de cette tâche ({zone}).",
      content: "Ce que reçoit {app}",
      noFields: "Cette application n'a besoin de rien d'autre.",
      after: "Après l'exécution",
      notifyPlaceholder: "Facultatif. Un message après chaque exécution, réussie ou non.",
      formChanged: "Le formulaire de l’application a changé depuis son ouverture ; rechargez-le, vérifiez les champs puis enregistrez à nouveau.",
    },
    validation: {
      required: "Ce champ est obligatoire.",
      minLength: "Doit contenir au moins {min} caractères.",
      maxLength: "Doit contenir au maximum {max} caractères.",
      minItems: "Sélectionnez au moins {min} éléments.",
      maxItems: "Sélectionnez au maximum {max} éléments.",
      minNumber: "Doit être supérieur ou égal à {min}.",
      gtNumber: "Doit être supérieur à {min}.",
      maxNumber: "Doit être inférieur ou égal à {max}.",
      ltNumber: "Doit être inférieur à {max}.",
      invalidInteger: "Saisissez un nombre entier.",
      invalidNumber: "Saisissez un nombre valide.",
      invalidBoolean: "Choisissez oui ou non.",
      invalidArray: "Saisissez une liste.",
      invalidObject: "Saisissez un objet.",
      invalidUrl: "Saisissez une URL valide.",
      invalidEmail: "Saisissez une adresse e-mail valide.",
      invalidOption: "Sélectionnez une option valide.",
      invalidFormat: "Format invalide.",
    },
    definitionStatus: {
      PENDING_REVIEW: "En attente de validation",
      PUBLISHED: "Publié",
      UNUSED: "Inutilisé",
    },
    action: { runNow: "Exécuter maintenant" },
    card: {
      viewResult: runTextFr.card.viewResult,
      viewEarlierResult: "Voir le résultat précédent",
      noResult: "Aucun résultat",
    },
    notice: {
      applicationsFailed: "Impossible de lire les applications planifiables ; la création de tâches est temporairement indisponible.",
      applicationsMissing: "Cette page ne connaît pas le nom de l’application {ids} déclarée par le service ; la création de tâches est suspendue. Demandez à un administrateur de vérifier l’installation.",
      noApplication: "Aucune cible ne peut être planifiée pour vous actuellement.",
    },
    duration: { ...runTextFr.duration, took: "Durée : {time}" },
    panelFields: {
      settings: "Paramètres", state: "État", nextRun: "Prochaine exécution", lastRun: "Dernière exécution",
      lastRunAt: "Date de la dernière exécution", lastRunSummary: "Résumé de la dernière exécution", latestResultPath: "Dernier résultat",
      resultStateLabel: "Résultat",
      pauseReason: "Motif de la mise en pause",
      stateOn: "Activée", stateOff: "Désactivée", statePaused: "En pause",
      targetName: "Cible", definitionStatus: "Statut de la définition", version: "Version",
      executorId: "Exécuteur", coauthorIds: "Coauteurs", reviewedBy: "Dernière publication par",
    },
    runError: runTextFr.runError,
    pauseGuidance: {
      creator_unavailable: "Reprend automatiquement dès que l’exécuteur redevient un membre actif du domaine, ou modifiez la tâche pour changer d’exécuteur.",
      application_unavailable: "Reprend automatiquement dès que l’application est de nouveau disponible dans ce domaine ; reste en pause tant qu’elle est désinstallée.",
      permission_denied: "Rétablissez les droits requis pour l’exécuteur, ou modifiez la tâche pour changer d’exécuteur et enregistrez afin de reprendre.",
      target_unavailable: "Vérifiez que la cible est publiée et disponible, ou modifiez la tâche pour choisir une cible valide et enregistrez afin de reprendre.",
      definition_changed: "Cliquez sur « Vérifier et enregistrer » pour valider les champs ou l’exécuteur mis à jour et reprendre.",
    },
    frequency: {
      every: {
        minute: "Chaque minute | Toutes les {n} minutes",
        hour: "Chaque heure | Toutes les {n} heures",
        day: "Chaque jour | Tous les {n} jours",
      },
      daily: "Chaque jour à {time}",
      weekly: "Chaque {weekday} à {time}",
      monthly: "Le {day} de chaque mois à {time}",
      cron: "Cron {expression}",
    },
    panelErrors: {
      revisionConflict: "La tâche a changé. Rechargez-la avant de la modifier.",
    },
    panelSettings: {
      title: "Titre",
      description: "Description",
      targetKind: "Type de cible",
      appId: "Application",
      targetId: "Cible",
      frequency: "Fréquence",
      timeZone: "Fuseau horaire",
      notifyEmail: "E-mail de notification",
      executorId: "Identité d’exécution planifiée",
      executorHelp: "Les exécutions planifiées utilisent les droits et les identifiants de ce membre. Laissez vide pour utiliser l’identité du créateur.",
      coauthorIds: "Coauteurs",
      coauthorHelp: "Les coauteurs peuvent consulter et modifier la tâche, puis l’exécuter immédiatement sous leur propre identité. La publication et l’activation exigent des droits distincts.",
      enabled: "Exécuter selon le calendrier",
      createEnabledHelp: "Publier et activer la planification immédiatement ; désactivez pour enregistrer en attente de validation.",
      parameters: "Paramètres de l’action (JSON)",
      runStartParameters: "Paramètres d’heure de début",
      runStartParametersHelp: "Paramètres horaires remplis automatiquement avec l’heure de début de chaque exécution.",
      inputs: "Entrées du workflow (JSON)",
      requester: "Demandeur",
      requesterHelp: "Identifiant de connexion du demandeur pour les exécutions planifiées. Laissez vide pour utiliser l’exécuteur ; les exécutions manuelles utilisent toujours l’utilisateur courant.",
      goalText: "Objectif",
    },
    panelManagement: {
      save: "Enregistrer la tâche", create: "Créer une tâche", setEnabled: "Modifier l’état de la tâche", setStatus: "Modifier le statut",
      enabled: "La tâche a été activée.", disabled: "La tâche a été désactivée.",
      delete: "Supprimer la tâche",
      deleteImpact: "La tâche et son historique d’exécution seront supprimés.",
      deleted: "Tâche « {name} » supprimée",
    },
    panelRunStarted: "L’exécution a commencé.",
    runStatus: runTextFr.runStatus,
  },
  "de": {
    loadFailed: "Die geplanten Aufgaben konnten nicht geladen werden.",
    form: {
      app: "Anwendung",
      appUnknown: "Nicht installiert",
      targetUnavailable: "Nicht verfügbar",
      serviceZone: "In der Zeitzone des Dienstes ({zone}).",
      taskZone: "In der Zeitzone dieser Aufgabe ({zone}).",
      content: "Was {app} erhält",
      noFields: "Diese Anwendung braucht nichts weiter.",
      after: "Nach der Ausführung",
      notifyPlaceholder: "Optional. Eine Nachricht nach jeder Ausführung, bei Erfolg und bei Fehler.",
      formChanged: "Das Formular der Anwendung hat sich seit dem Öffnen geändert; laden Sie es neu, prüfen Sie die Felder und speichern Sie erneut.",
    },
    validation: {
      required: "Dieses Feld ist erforderlich.",
      minLength: "Muss mindestens {min} Zeichen enthalten.",
      maxLength: "Darf höchstens {max} Zeichen enthalten.",
      minItems: "Wählen Sie mindestens {min} Einträge aus.",
      maxItems: "Wählen Sie höchstens {max} Einträge aus.",
      minNumber: "Muss mindestens {min} sein.",
      gtNumber: "Muss größer als {min} sein.",
      maxNumber: "Darf höchstens {max} sein.",
      ltNumber: "Muss kleiner als {max} sein.",
      invalidInteger: "Geben Sie eine ganze Zahl ein.",
      invalidNumber: "Geben Sie eine gültige Zahl ein.",
      invalidBoolean: "Wählen Sie Ja oder Nein.",
      invalidArray: "Geben Sie eine Liste ein.",
      invalidObject: "Geben Sie ein Objekt ein.",
      invalidUrl: "Geben Sie eine gültige URL ein.",
      invalidEmail: "Geben Sie eine gültige E-Mail-Adresse ein.",
      invalidOption: "Wählen Sie eine gültige Option aus.",
      invalidFormat: "Ungültiges Format.",
    },
    definitionStatus: {
      PENDING_REVIEW: "Prüfung ausstehend",
      PUBLISHED: "Veröffentlicht",
      UNUSED: "Ungenutzt",
    },
    action: { runNow: "Jetzt ausführen" },
    card: {
      viewResult: runTextDe.card.viewResult,
      viewEarlierResult: "Vorheriges Ergebnis anzeigen",
      noResult: "Noch kein Ergebnis",
    },
    notice: {
      applicationsFailed: "Die planbaren Anwendungen konnten nicht geladen werden; neue Aufgaben sind vorübergehend nicht verfügbar.",
      applicationsMissing: "Auf dieser Seite fehlt ein Name für die vom Dienst gemeldete Anwendung {ids}; das Erstellen neuer Aufgaben wurde deaktiviert. Bitten Sie eine Administration, die Installation zu prüfen.",
      noApplication: "Derzeit ist kein Ziel für Ihre Zeitplanung verfügbar.",
    },
    duration: { ...runTextDe.duration, took: "Dauer: {time}" },
    panelFields: {
      settings: "Einstellungen", state: "Status", nextRun: "Nächste Ausführung", lastRun: "Letzte Ausführung",
      lastRunAt: "Zeit der letzten Ausführung", lastRunSummary: "Zusammenfassung der letzten Ausführung", latestResultPath: "Letztes Ergebnis",
      resultStateLabel: "Ergebnis",
      pauseReason: "Grund für Pause",
      stateOn: "Aktiv", stateOff: "Deaktiviert", statePaused: "Pausiert",
      targetName: "Ziel", definitionStatus: "Definitionsstatus", version: "Version",
      executorId: "Ausführender", coauthorIds: "Mitautoren", reviewedBy: "Zuletzt veröffentlicht von",
    },
    runError: runTextDe.runError,
    pauseGuidance: {
      creator_unavailable: "Wird automatisch fortgesetzt, sobald der Ausführende wieder ein aktives Domänenmitglied ist, oder bearbeiten Sie die Aufgabe, um einen anderen Ausführenden zu wählen.",
      application_unavailable: "Wird automatisch fortgesetzt, sobald die Anwendung in dieser Domäne wieder verfügbar ist; bleibt pausiert, solange sie deinstalliert ist.",
      permission_denied: "Stellen Sie die erforderlichen Rechte des Ausführenden wieder her oder bearbeiten Sie die Aufgabe, ändern Sie den Ausführenden und speichern Sie zum Fortsetzen.",
      target_unavailable: "Stellen Sie sicher, dass das Ziel veröffentlicht und verfügbar ist, oder bearbeiten Sie die Aufgabe, wählen Sie ein gültiges Ziel und speichern Sie zum Fortsetzen.",
      definition_changed: "Klicken Sie auf „Prüfen und speichern“, um die aktualisierten Felder oder den Ausführenden zu bestätigen und fortzusetzen.",
    },
    frequency: {
      every: {
        minute: "Jede Minute | Alle {n} Minuten",
        hour: "Jede Stunde | Alle {n} Stunden",
        day: "Jeden Tag | Alle {n} Tage",
      },
      daily: "Jeden Tag um {time}",
      weekly: "Jeden {weekday} um {time}",
      monthly: "Am {day}. jedes Monats um {time}",
      cron: "Cron {expression}",
    },
    panelErrors: {
      revisionConflict: "Die Aufgabe wurde geändert. Laden Sie sie vor dem Bearbeiten neu.",
    },
    panelSettings: {
      title: "Titel",
      description: "Beschreibung",
      targetKind: "Zieltyp",
      appId: "Anwendung",
      targetId: "Ziel",
      frequency: "Häufigkeit",
      timeZone: "Zeitzone",
      notifyEmail: "Benachrichtigungs-E-Mail",
      executorId: "Ausführungsidentität für den Zeitplan",
      executorHelp: "Geplante Ausführungen verwenden die Rechte und Hintergrund-Anmeldedaten dieses Mitglieds. Bleibt das Feld leer, gilt die Identität des Erstellers.",
      coauthorIds: "Mitautoren",
      coauthorHelp: "Mitautoren können die Aufgabe ansehen, bearbeiten und sofort mit ihrer eigenen Identität ausführen. Veröffentlichung und Aktivierung erfordern gesonderte Rechte.",
      enabled: "Zeitgesteuert ausführen",
      createEnabledHelp: "Sofort veröffentlichen und nach Zeitplan ausführen; zum Speichern im Status „Prüfung ausstehend“ deaktivieren.",
      parameters: "Aktionsparameter (JSON)",
      runStartParameters: "Startzeit-Parameter",
      runStartParametersHelp: "Zeitparameter, die beim Start jeder Ausführung automatisch mit der Startzeit befüllt werden.",
      inputs: "Workflow-Eingaben (JSON)",
      requester: "Antragsteller",
      requesterHelp: "Anmeldename des Workflow-Antragstellers bei geplanten Ausführungen. Leer lassen für den Ausführenden; manuelle Läufe nutzen immer den aktuellen Benutzer.",
      goalText: "Ziel",
    },
    panelManagement: {
      save: "Aufgabe speichern", create: "Aufgabe erstellen", setEnabled: "Aufgabenstatus ändern", setStatus: "Status ändern",
      enabled: "Die Aufgabe wurde aktiviert.", disabled: "Die Aufgabe wurde deaktiviert.",
      delete: "Aufgabe löschen",
      deleteImpact: "Die Aufgabe und ihr Ausführungsverlauf werden gelöscht.",
      deleted: "Aufgabe „{name}“ gelöscht",
    },
    panelRunStarted: "Die Ausführung wurde gestartet.",
    runStatus: runTextDe.runStatus,
  },
  "it": {
    loadFailed: "Impossibile caricare le attività pianificate.",
    form: {
      app: "Applicazione",
      appUnknown: "Non installata",
      targetUnavailable: "Non disponibile",
      serviceZone: "Nel fuso orario del servizio ({zone}).",
      taskZone: "Nel fuso orario di questa attività ({zone}).",
      content: "Cosa riceve {app}",
      noFields: "Questa applicazione non ha bisogno d'altro.",
      after: "Dopo l'esecuzione",
      notifyPlaceholder: "Facoltativo. Un messaggio dopo ogni esecuzione, riuscita o meno.",
      formChanged: "Il modulo dell’applicazione è cambiato da quando l’hai aperto; ricaricalo, controlla i campi e salva di nuovo.",
    },
    validation: {
      required: "Questo campo è obbligatorio.",
      minLength: "Deve contenere almeno {min} caratteri.",
      maxLength: "Può contenere al massimo {max} caratteri.",
      minItems: "Seleziona almeno {min} elementi.",
      maxItems: "Seleziona al massimo {max} elementi.",
      minNumber: "Deve essere almeno {min}.",
      gtNumber: "Deve essere maggiore di {min}.",
      maxNumber: "Deve essere al massimo {max}.",
      ltNumber: "Deve essere minore di {max}.",
      invalidInteger: "Inserisci un numero intero.",
      invalidNumber: "Inserisci un numero valido.",
      invalidBoolean: "Scegli sì o no.",
      invalidArray: "Inserisci un elenco.",
      invalidObject: "Inserisci un oggetto.",
      invalidUrl: "Inserisci un URL valido.",
      invalidEmail: "Inserisci un indirizzo e-mail valido.",
      invalidOption: "Seleziona un'opzione valida.",
      invalidFormat: "Formato non valido.",
    },
    definitionStatus: {
      PENDING_REVIEW: "In attesa di revisione",
      PUBLISHED: "Pubblicato",
      UNUSED: "Inutilizzato",
    },
    action: { runNow: "Esegui ora" },
    card: {
      viewResult: runTextIt.card.viewResult,
      viewEarlierResult: "Visualizza risultato precedente",
      noResult: "Nessun risultato",
    },
    notice: {
      applicationsFailed: "Impossibile leggere le applicazioni pianificabili; la creazione di nuove attività non è al momento disponibile.",
      applicationsMissing: "Questa pagina non ha un nome per l’applicazione {ids} dichiarata dal servizio; la creazione di nuove attività è disattivata. Chiedi a un amministratore di verificare l’installazione.",
      noApplication: "Al momento non hai destinazioni disponibili per la pianificazione.",
    },
    duration: { ...runTextIt.duration, took: "Durata: {time}" },
    panelFields: {
      settings: "Impostazioni", state: "Stato", nextRun: "Prossima esecuzione", lastRun: "Ultima esecuzione",
      lastRunAt: "Data dell’ultima esecuzione", lastRunSummary: "Riepilogo dell’ultima esecuzione", latestResultPath: "Ultimo risultato",
      resultStateLabel: "Risultato",
      pauseReason: "Motivo della pausa",
      stateOn: "Attiva", stateOff: "Disattivata", statePaused: "In pausa",
      targetName: "Destinazione", definitionStatus: "Stato della definizione", version: "Versione",
      executorId: "Esecutore", coauthorIds: "Coautori", reviewedBy: "Ultima pubblicazione di",
    },
    runError: runTextIt.runError,
    pauseGuidance: {
      creator_unavailable: "Riprende automaticamente quando l’esecutore torna a essere un membro attivo del dominio, oppure modifica l’attività per scegliere un altro esecutore.",
      application_unavailable: "Riprende automaticamente quando l’applicazione torna disponibile in questo dominio; resta in pausa finché è disinstallata.",
      permission_denied: "Ripristina i permessi richiesti per l’esecutore oppure modifica l’attività per cambiare esecutore e salva per riprendere.",
      target_unavailable: "Verifica che la destinazione sia pubblicata e disponibile oppure modifica l’attività per sceglierne una valida e salva per riprendere.",
      definition_changed: "Fai clic su «Verifica e salva» per confermare i campi o l’esecutore aggiornati e riprendere.",
    },
    frequency: {
      every: {
        minute: "Ogni minuto | Ogni {n} minuti",
        hour: "Ogni ora | Ogni {n} ore",
        day: "Ogni giorno | Ogni {n} giorni",
      },
      daily: "Ogni giorno alle {time}",
      weekly: "Ogni {weekday} alle {time}",
      monthly: "Il giorno {day} di ogni mese alle {time}",
      cron: "Cron {expression}",
    },
    panelErrors: {
      revisionConflict: "L’attività è cambiata. Ricaricala prima di modificarla.",
    },
    panelSettings: {
      title: "Titolo",
      description: "Descrizione",
      targetKind: "Tipo di destinazione",
      appId: "Applicazione",
      targetId: "Destinazione",
      frequency: "Frequenza",
      timeZone: "Fuso orario",
      notifyEmail: "Email di notifica",
      executorId: "Identità di esecuzione pianificata",
      executorHelp: "Le esecuzioni pianificate usano i permessi e le credenziali in background di questo membro. Lascia il campo vuoto per usare l’identità del creatore.",
      coauthorIds: "Coautori",
      coauthorHelp: "I coautori possono visualizzare e modificare l’attività ed eseguirla subito con la propria identità. La pubblicazione e l’attivazione richiedono permessi distinti.",
      enabled: "Esegui secondo pianificazione",
      createEnabledHelp: "Pubblica e attiva subito l’esecuzione pianificata; disattiva per salvare in attesa di revisione.",
      parameters: "Parametri dell’azione (JSON)",
      runStartParameters: "Parametri di ora di avvio",
      runStartParametersHelp: "Parametri temporali compilati automaticamente con l’ora di avvio di ciascuna esecuzione.",
      inputs: "Input del workflow (JSON)",
      requester: "Richiedente",
      requesterHelp: "Nome di accesso del richiedente per le esecuzioni pianificate. Lascia vuoto per usare l’esecutore; le esecuzioni manuali usano sempre l’utente corrente.",
      goalText: "Obiettivo",
    },
    panelManagement: {
      save: "Salva attività", create: "Crea attività", setEnabled: "Modifica lo stato dell’attività", setStatus: "Cambia stato",
      enabled: "L’attività è stata attivata.", disabled: "L’attività è stata disattivata.",
      delete: "Elimina attività",
      deleteImpact: "L’attività e la sua cronologia di esecuzione verranno eliminate.",
      deleted: "Attività «{name}» eliminata",
    },
    panelRunStarted: "L’esecuzione è iniziata.",
    runStatus: runTextIt.runStatus,
  },
};
