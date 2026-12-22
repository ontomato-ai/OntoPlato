// GeWu Sync: fixed owner capabilities. These paths are never accepted as input
// to the server; each operation has its own registration and impact check.
export const syncFeatures = {
  api: { type: "platform:SyncApiSource", input: "apiResource", component: "GewuSyncApiSources", title: "API 源" },
  flows: { type: "platform:SyncFlow", input: "flowResource", component: "GewuSyncFlows", title: "同步编排" },
  tools: { type: "platform:SyncTool", input: "toolResource", component: "GewuSyncTools", title: "数据工具" },
  targets: { type: "platform:SyncTarget", input: "platformTarget", component: "GewuDataSync", title: "平台同步目标" },
  batches: { type: "platform:SyncBatch", input: "batchTarget", component: "GewuDataSync", title: "同步任务" },
} as const;
export type SyncFeature = keyof typeof syncFeatures;
export interface SyncEndpoint {
  feature: SyncFeature;
  method: "GET" | "POST" | "PATCH" | "DELETE";
  path: string;
  query?: readonly string[];
  projectBody?: boolean;
  admin?: boolean;
}
export interface SyncAction extends SyncEndpoint {
  name: string;
  label: string;
  english: string;
}
export interface SyncRead extends SyncEndpoint { name: string }

const api = "/data-access/api-sources";
const execution = "/application/execution";
const ontology = "/application/ontology-sync";
const ns = "/projects/:project/namespaces";
const semantics = "/analytics-semantics";
const archive = "/application/manual-export";
const get = (feature: SyncFeature, name: string, path: string, query?: string[]): SyncRead =>
  ({ feature, name, method: "GET", path, query });

export const syncReads: readonly SyncRead[] = [
  get("targets", "platformTargets", "/application/targets/platform-datasource"),
  get("batches", "syncContext", "/auth/permission-snapshot"),
  get("api", "apiBindings", api + "/bindings"),
  get("api", "apiPolicies", api + "/policies"),
  get("api", "apiDispatches", api + "/dispatches", ["limit"]),
  get("flows", "flowOverview", execution + "/overview"),
  get("flows", "flowPermission", "/auth/permission-snapshot"),
  { ...get("flows", "flowAsset", execution + "/assets/:id"), admin: true },
  get("flows", "flowRun", execution + "/runs/:id", ["node_id"]),
  get("flows", "flowCompare", execution + "/versions/compare", ["before", "after"]),
  get("tools", "namespaces", ns),
  get("tools", "remoteClasses", "/projects/:project/m3/preview/classes", ["namespace_id"]),
  { ...get("tools", "structureDiff", ontology + "/diff", ["namespace_id"]), method: "POST" },
  get("tools", "structurePreview", ontology + "/preview", ["namespace_id"]),
  get("tools", "structureOperations", ontology + "/operations", ["namespace_id"]),
  get("tools", "structureOperation", ontology + "/operations/:id"),
  get("tools", "structureProgress", "/application/onn-sync-runs/:id/progress"),
  get("tools", "ontomapPreview", ontology + "/jsonrule/preview", ["namespace_id", "jsonrule_format"]),
  { ...get("tools", "semanticDiff", semantics + "/smartqa/diff"), method: "POST", projectBody: true },
  get("tools", "exportHistory", archive + "/history"),
  { ...get("tools", "mqlPreview", "/application/mql-import/preview"), method: "POST" },
];

function action(feature: SyncFeature, name: string, label: string, english: string,
  path: string, options: Partial<Omit<SyncEndpoint, "feature" | "path">> = {}): SyncAction {
  return { feature, name, label, english, method: "POST", path, ...options };
}
const flow = (name: string, label: string, english: string, path: string, method: "DELETE" | "POST" = "POST") =>
  action("flows", name, label, english, execution + path, { admin: true, method });

export const syncActions: readonly SyncAction[] = [
  action("targets", "usePlatformTarget", "使用平台同步目标", "Use platform sync target",
    "/application/targets/platform-auto", { query: ["candidate_key"] }),
  action("batches", "cancelBatch", "取消同步批次", "Cancel batch", "/application/releases/:id/cancel"),
  action("batches", "resumeBatch", "按原计划从断点续跑", "Resume batch", "/application/releases/:id/resume"),
  action("api", "certifyBinding", "认证 API 表增量能力", "Certify API binding", api + "/bindings/:id/certify", { projectBody: true }),
  action("api", "createPolicy", "新建 API 同步策略", "Create API policy", api + "/policies", { projectBody: true }),
  action("api", "updatePolicy", "更新 API 同步策略", "Update API policy", api + "/policies/:id", { method: "PATCH", projectBody: true }),
  action("api", "deletePolicy", "删除 API 同步策略", "Delete API policy", api + "/policies/:id", { method: "DELETE", query: ["force"] }),
  action("api", "dispatchPolicy", "按策略派发 API 同步", "Dispatch API policy", api + "/policies/:id/run-now"),
  action("api", "retryDispatch", "重试 API 派发", "Retry API dispatch", api + "/dispatches/:id/retry", { projectBody: true }),
  action("api", "initializeDispatch", "初始化本次派发目标", "Initialize dispatch target", api + "/dispatches/:id/initialize-target"),
  action("api", "deleteDispatch", "删除 API 派发记录", "Delete dispatch record", api + "/dispatches/:id", { method: "DELETE" }),
  flow("publishFlow", "发布同步流程版本", "Publish flow", "/dags"),
  flow("deleteFlow", "删除同步流程及版本", "Delete flow versions", "/dags/:id", "DELETE"),
  flow("runFlow", "提交同步流程运行", "Start flow", "/dags/:id/runs"),
  flow("cancelFlow", "取消流程运行", "Cancel flow", "/runs/:id/cancel"),
  flow("retryFlow", "重试流程运行", "Retry flow", "/runs/:id/retry"),
  flow("deleteFlowRun", "删除流程运行记录", "Delete flow run", "/runs/:id", "DELETE"),
  flow("publishScript", "验证并发布同步脚本", "Publish sync script", "/scripts"),
  flow("testScript", "试运行同步脚本", "Test sync script", "/scripts/:id/test-runs"),
  flow("deleteScript", "删除同步脚本及版本", "Delete sync script versions", "/scripts/:id", "DELETE"),
  action("tools", "publishStructure", "同步命名空间的本体结构", "Sync ontology structure", "/application/onn-sync-runs"),
  action("tools", "createNamespace", "创建命名空间", "Create namespace", ns),
  action("tools", "publishOntomap", "推送 ontomap", "Publish ontomap", ontology + "/jsonrule/run", { query: ["namespace_id", "jsonrule_format"] }),
  action("tools", "publishSemantics", "同步选定的术语或知识", "Publish semantic assets", semantics + "/publish-to-smartqa", { projectBody: true }),
  action("tools", "pullSemantics", "从问数同步术语或知识", "Pull semantic assets", semantics + "/sync-from-smartqa", { projectBody: true }),
  action("tools", "createSemantic", "添加术语或知识", "Add semantic asset", semantics, { projectBody: true }),
  action("tools", "generateExport", "生成 MQL 导出", "Generate MQL export", archive + "/generate"),
  action("tools", "cancelExport", "取消 MQL 导出", "Cancel MQL export", archive + "/:id/cancel"),
];
export const syncOperationId = (spec: SyncAction) => "sync." + spec.feature + "." + spec.name;
export const syncResult = (spec: SyncRead) => syncFeatures[spec.feature].type + "/" + spec.name;
