// 本体服务接口文档（第三方对接参考）。
import { t } from '@/i18n'

// 内容与 backend/app/api/ontology/service_catalog.py 与 mcp_server.py 的真实契约保持一致。

export const ONTOLOGY_API_REFERENCE_TITLE = t('本体服务接口文档')
export const ONTOLOGY_API_REFERENCE_VERSION = 'v1.0'

export const ONTOLOGY_API_CONVENTIONS = {
  baseUrl: t('https://<平台地址>/api'),
  authRows: [
    { item: t('认证方式'), detail: t('API Key：请求头 X-API-Key-ID 与 X-API-Key-Secret（服务密钥在“应用与消费 → 应用绑定”中生成，明文只显示一次）') },
    { item: t('调用方身份'), detail: t('API Client 的 tenant_id 必须与激活的应用绑定的 consumer_key 一致；客户端必须绑定当前项目') },
    { item: t('版本固定'), detail: t('URL 始终携带 ontology_version_id（固化版本 ID），不存在 latest；工作稿变化不影响已发布版本') },
    { item: t('环境'), detail: t('environment_key 参数（默认 default）必须与绑定环境一致') },
    { item: t('内容编码'), detail: t('请求与响应均为 UTF-8 JSON；时间字段为 ISO 8601') },
  ],
  scopeRows: [
    { scope: 'ontology.registry.read', usage: t('读取本体语义版本包（对象、属性、关系、映射契约）') },
    { scope: 'ontology.services.read', usage: t('读取服务目录、MCP 资源列表') },
    { scope: 'ontology.services.invoke', usage: t('调用已发布的 Action / Function') },
    { scope: 'ontology.services.action.confirm', usage: t('确认执行 Action（写操作二次确认）') },
  ],
  successEnvelope: t('{\n  "code": 200,\n  "message": "本体服务目录已查询",\n  "data": { ... }\n}'),
  errorEnvelope: t('HTTP 状态码与业务错误同义；错误响应体：\n{\n  "code": 400,\n  "message": "人类可读的中文错误说明",\n  "error_type": "HTTPException",\n  "detail": { ... }   // 部分错误附带结构化详情\n}'),
}

export const ONTOLOGY_API_ENDPOINTS = [
  {
    id: 'catalog',
    method: 'GET',
    path: '/v1/ontology/{ontology_id}/services/versions/{ontology_version_id}/catalog',
    scope: 'ontology.services.read',
    summary: t('读取某个固化版本的服务目录：数据服务（REST 目录 / 语义版本包 / MCP）与已发布的 Action / Function 清单。'),
    query: [
      { name: 'project_id', required: true, description: t('项目 ID，必须与 API Client 所属项目一致') },
      { name: 'environment_key', required: false, description: t('环境标识，默认 default') },
    ],
    headers: [
      { name: 'X-API-Key-ID', required: true, description: t('服务密钥 ID') },
      { name: 'X-API-Key-Secret', required: true, description: t('服务密钥 Secret') },
    ],
    response: [
      { name: 'contract_version', type: 'string', description: t('目录契约版本 ontology-service-catalog/v1') },
      { name: 'service_status', type: 'string', description: t('available（全部可用）/ degraded（部分可用）/ empty') },
      { name: 'ontology', type: 'object', description: t('本体与版本信息（id、namespace、version_id、version、content_hash）') },
      { name: 'release', type: 'object', description: t('发布信息：ontology_version_id、version、content_hash 等') },
      { name: 'summary', type: 'object', description: 'total_count / action_count / function_count / data_service_count / callable_count' },
      { name: 'services[]', type: 'array', description: t('服务清单：service_id、kind（data/action/function）、display_name、service_state、callable、blockers、endpoint、scope、contract') },
      { name: 'catalog_endpoint', type: 'string', description: t('本目录自身的完整访问地址') },
    ],
    example: t('curl -X GET "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/catalog?project_id=<项目ID>" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>"'),
    notes: [t('数据服务（kind=data）不依赖 Action/Function，固化版本始终存在。'), t('blockers 字段说明能力不可调用的具体原因。')],
  },
  {
    id: 'package',
    method: 'GET',
    path: '/v1/ontology/{ontology_id}/services/versions/{ontology_version_id}/package',
    scope: 'ontology.registry.read',
    summary: t('读取某个固化版本的本体语义版本包：业务域、对象、属性、关系与字段映射的只读快照（不随工作稿变化）。'),
    query: [
      { name: 'project_id', required: true, description: t('项目 ID') },
      { name: 'environment_key', required: false, description: t('环境标识，默认 default') },
    ],
    headers: [
      { name: 'X-API-Key-ID', required: true, description: t('服务密钥 ID') },
      { name: 'X-API-Key-Secret', required: true, description: t('服务密钥 Secret') },
    ],
    response: [
      { name: 'contract_version', type: 'string', description: t('注册表契约版本 ontology-registry/v1') },
      { name: 'ontology', type: 'object', description: t('本体与版本信息（id、project_id、namespace、version_id、version、status、content_hash）') },
      { name: 'semantic_revision', type: 'object', description: t('语义修订引用（id）') },
      { name: 'mapping_bundle', type: 'object', description: t('该版本绑定的不可变映射包（id）') },
      { name: 'snapshot', type: 'object', description: t('语义快照：domains / classes / relationships / actions / functions') },
      { name: 'mappings', type: 'array', description: t('字段映射定义列表') },
      { name: 'capabilities', type: 'object', description: t('该版本包含的 actions[] 与 functions[]（契约投影，不含敏感信息）') },
      { name: 'stats', type: 'object', description: 'domain_count / object_count / relationship_count / action_count / function_count / mapping_count' },
      { name: 'consumer', type: 'object', description: t('当前调用方的绑定上下文（consumer_key / environment_key / ontology_version_id）') },
    ],
    example: t('curl -X GET "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/package?project_id=<项目ID>" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>"'),
    notes: [t('响应经过安全脱敏：凭证、密钥与源码类字段不会出现在版本包中。')],
  },
  {
    id: 'function-run',
    method: 'POST',
    path: '/v1/ontology/{ontology_id}/services/versions/{ontology_version_id}/functions/{capability_key}:run',
    scope: 'ontology.services.invoke',
    summary: t('调用某个固化版本中已发布的 Function（查询 / 计算，只读或纯计算，不写业务数据）。'),
    query: [
      { name: 'project_id', required: true, description: t('项目 ID') },
    ],
    headers: [
      { name: 'X-API-Key-ID', required: true, description: t('服务密钥 ID') },
      { name: 'X-API-Key-Secret', required: true, description: t('服务密钥 Secret') },
      { name: 'Content-Type', required: true, description: 'application/json' },
    ],
    body: [
      { name: 'environment_key', type: 'string', required: false, description: t('环境标识，默认 default') },
      { name: 'inputs', type: 'object', required: true, description: t('按该 Function 输入 Schema 组织参数') },
      { name: 'entity_key', type: 'string', required: false, description: t('目标对象标识；不传则由能力自行决定') },
      { name: 'execution_id', type: 'string', required: false, description: t('调用方自定义执行标识，用于对账') },
    ],
    response: [
      { name: 'version', type: 'string', description: t('结果协议版本 v2') },
      { name: 'status', type: 'string', description: t('completed / failed / waiting_confirmation 等') },
      { name: 'success', type: 'boolean', description: t('是否成功') },
      { name: 'summary', type: 'string', description: t('结果摘要（中文）') },
      { name: 'data', type: 'object', description: t('Function 返回的业务数据') },
      { name: 'error', type: 'object', description: t('失败时的 {code, message}') },
    ],
    example: t('curl -X POST "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/functions/<function_key>:run?project_id=<项目ID>" \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>" \\\n  -d \'{"inputs": { }}\''),
    notes: [t('capability_key 来自服务目录 services[] 中 kind=function 的 key 字段。')],
  },
  {
    id: 'action-invoke',
    method: 'POST',
    path: '/v1/ontology/{ontology_id}/services/versions/{ontology_version_id}/actions/{capability_key}:invoke',
    scope: t('ontology.services.invoke（确认执行另需 ontology.services.action.confirm）'),
    summary: t('调用某个固化版本中已发布的 Action（写操作，会改变业务数据）。'),
    query: [
      { name: 'project_id', required: true, description: t('项目 ID') },
    ],
    headers: [
      { name: 'X-API-Key-ID', required: true, description: t('服务密钥 ID') },
      { name: 'X-API-Key-Secret', required: true, description: t('服务密钥 Secret') },
      { name: 'Content-Type', required: true, description: 'application/json' },
    ],
    body: [
      { name: 'environment_key', type: 'string', required: false, description: t('环境标识，默认 default') },
      { name: 'inputs', type: 'object', required: true, description: t('按该 Action 输入 Schema 组织参数') },
      { name: 'entity_key', type: 'string', required: false, description: t('目标对象标识') },
      { name: 'idempotency_key', type: 'string', required: true, description: t('幂等键：本次操作唯一标识，平台据此追溯，转发给业务 Provider') },
      { name: 'confirmed', type: 'boolean', required: false, description: t('是否确认执行；需要确认的 Action 先以 false 调用获得待确认状态') },
      { name: 'execution_id', type: 'string', required: false, description: t('调用方自定义执行标识') },
    ],
    response: [
      { name: 'version', type: 'string', description: t('结果协议版本 v2') },
      { name: 'status', type: 'string', description: t('completed / waiting_confirmation / failed 等') },
      { name: 'success', type: 'boolean', description: t('是否成功') },
      { name: 'summary', type: 'string', description: t('结果摘要（中文）') },
      { name: 'data', type: 'object', description: t('执行结果；需要确认时含 confirmation_required=true') },
      { name: 'error', type: 'object', description: t('失败时的 {code, message}') },
    ],
    example: t('curl -X POST "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/actions/<action_key>:invoke?project_id=<项目ID>" \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>" \\\n  -d \'{"inputs": { }, "idempotency_key": "<本次操作唯一标识>", "confirmed": true}\''),
    notes: [t('未提供 idempotency_key 会被直接拒绝。'), t('需要确认的 Action：先以 confirmed=false 调用，返回 waiting_confirmation 后，用同一幂等键以 confirmed=true 再次调用完成执行。')],
  },
  {
    id: 'mcp',
    method: 'POST',
    path: '/v1/ontology/{ontology_id}/services/versions/{ontology_version_id}/mcp',
    scope: t('ontology.services.read（资源）/ ontology.services.invoke（工具调用）'),
    summary: t('MCP（Model Context Protocol）端点：以 JSON-RPC 2.0 暴露本体资源（版本包、服务目录）与已发布能力工具。'),
    query: [
      { name: 'project_id', required: true, description: t('项目 ID') },
      { name: 'environment_key', required: false, description: t('环境标识，默认 default') },
    ],
    headers: [
      { name: 'X-API-Key-ID', required: true, description: t('服务密钥 ID') },
      { name: 'X-API-Key-Secret', required: true, description: t('服务密钥 Secret') },
      { name: 'Content-Type', required: true, description: 'application/json' },
    ],
    body: [
      { name: 'jsonrpc', type: 'string', required: true, description: t('固定 "2.0"') },
      { name: 'id', type: 'string|number', required: true, description: t('请求标识，响应原样返回') },
      { name: 'method', type: 'string', required: true, description: 'initialize / ping / resources/list / resources/read / tools/list / tools/call' },
      { name: 'params', type: 'object', required: false, description: t('方法参数，见下方 MCP 方法说明') },
    ],
    response: [
      { name: 'jsonrpc', type: 'string', description: '"2.0"' },
      { name: 'id', type: 'string|number', description: t('请求标识') },
      { name: 'result', type: 'object', description: t('成功结果（工具调用结果统一包装为 text 内容）') },
      { name: 'error', type: 'object', description: t('失败时的 {code, message}，见错误码表') },
    ],
    example: t('curl -X POST "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/mcp?project_id=<项目ID>&environment_key=default" \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>" \\\n  -d \'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"my-app","version":"1.0"}}}\''),
    notes: [t('MCP 资源 URI 形如 ontology://<命名空间>/<版本>/package 与 ontology://<命名空间>/<版本>/catalog。'), t('工具名形如 ontology.function.<key> / ontology.action.<key>。')],
  },
]

export const ONTOLOGY_API_MCP_METHODS = [
  {
    method: 'initialize',
    summary: t('初始化会话，返回协议版本与能力声明。'),
    request: `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"my-app","version":"1.0"}}}`,
    response: `{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18","capabilities":{"resources":{"read":true,"listChanged":false},"tools":{"listChanged":false}},"serverInfo":{"name":"data-gov-ontology","version":"1.0"}}}`,
  },
  {
    method: 'resources/list',
    summary: t('列出本体资源：本体版本包（package）与服务目录（catalog）两个只读资源。'),
    request: `{"jsonrpc":"2.0","id":2,"method":"resources/list"}`,
    response: t('{"jsonrpc":"2.0","id":2,"result":{"resources":[{"uri":"ontology://<命名空间>/<版本>/package","name":"本体版本包","mimeType":"application/json"},{"uri":"ontology://<命名空间>/<版本>/catalog","name":"本体服务目录","mimeType":"application/json"}]}}'),
  },
  {
    method: 'resources/read',
    summary: t('读取指定资源内容；package 返回语义版本包，catalog 返回服务目录。'),
    request: t('{"jsonrpc":"2.0","id":3,"method":"resources/read","params":{"uri":"ontology://<命名空间>/<版本>/package"}}'),
    response: t('{"jsonrpc":"2.0","id":3,"result":{"contents":[{"uri":"ontology://<命名空间>/<版本>/package","mimeType":"application/json","text":"<JSON 内容>"}]}}'),
  },
  {
    method: 'tools/list',
    summary: t('列出已发布且可调用的 Action / Function 工具（数据服务不在此列，它们以资源形式提供）。'),
    request: `{"jsonrpc":"2.0","id":4,"method":"tools/list"}`,
    response: t('{"jsonrpc":"2.0","id":4,"result":{"tools":[{"name":"ontology.function.<function_key>","description":"<能力说明>","inputSchema":{...},"annotations":{"readOnlyHint":true,"destructiveHint":false}}]}}'),
  },
  {
    method: 'tools/call',
    summary: t('调用工具；arguments 中的 inputs 为能力入参，Action 还支持 idempotency_key 与 confirmed。'),
    request: `{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"ontology.function.<function_key>","arguments":{"inputs":{ }}}}`,
    response: t('{"jsonrpc":"2.0","id":5,"result":{"content":[{"type":"text","text":"<JSON 结果>"}],"isError":false}}'),
  },
  {
    method: 'ping / notifications/initialized',
    summary: t('心跳与初始化完成通知，返回空结果。'),
    request: `{"jsonrpc":"2.0","id":6,"method":"ping"}`,
    response: `{"jsonrpc":"2.0","id":6,"result":{}}`,
  },
]

export const ONTOLOGY_API_ERRORS = [
  { status: '401', scenario: t('缺少或无效的 API Key'), message: 'Missing API credentials. Provide X-API-Key-ID and X-API-Key-Secret headers. / Invalid API key' },
  { status: '403', scenario: t('Scope 不足'), message: 'Missing required scope: <scope>. Available: [...]' },
  { status: '403', scenario: t('IP 白名单或客户端状态'), message: 'IP address not allowed / Client account is inactive' },
  { status: '400', scenario: t('API Client 未绑定当前项目'), message: t('API Client 未绑定当前项目，不能读取本体服务') },
  { status: '400', scenario: t('没有激活的版本绑定'), message: t('消费方没有激活的版本绑定，不能调用本体服务') },
  { status: '400', scenario: t('能力不在发布契约中或不可调用'), message: t('指定能力不在该本体发布版本的服务目录中 / 本体服务当前不可调用：<原因>') },
  { status: '400', scenario: t('Action 缺少幂等键'), message: t('Action 对外服务调用必须提供 idempotency_key') },
  { status: '404', scenario: t('本体或版本不存在'), message: t('本体不存在 / 未找到指定本体版本') },
  { status: '422', scenario: t('请求体字段校验失败'), message: t('字段 \'xxx\' 验证失败: ...') },
  { status: '5xx', scenario: t('平台内部错误'), message: t('本体服务执行失败，请查看调用审计（MCP 场景统一隐藏内部细节）') },
]

export const ONTOLOGY_API_MCP_ERRORS = [
  { code: '-32600', scenario: t('请求体不是 JSON 对象'), message: t('MCP 请求必须是 JSON 对象') },
  { code: '-32601', scenario: t('未知方法'), message: t('未知 MCP 方法：<method>') },
  { code: '-32602', scenario: t('参数或 URI 不合法'), message: t('不支持的本体 Resource URI / 指定的本体服务不存在或当前不可调用') },
  { code: '-32001', scenario: t('API Client 未绑定当前项目'), message: t('API Client 未绑定当前项目') },
  { code: '-32003', scenario: t('Scope 不足'), message: t('API Key 缺少本体服务读取 Scope / API Key 缺少 ontology.services.invoke Scope') },
  { code: '-32004', scenario: t('绑定或服务门禁失败'), message: t('消费方没有激活的版本绑定，不能调用本体服务') },
  { code: '-32005', scenario: t('能力执行参数错误'), message: t('具体业务原因') },
  { code: '-32006', scenario: t('能力执行失败（隐藏内部细节）'), message: t('本体服务执行失败，请查看调用审计') },
]
