from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class BaseResponse(BaseModel):
    code: int = 200
    success: bool = True
    message: str = "ok"
    data: Any = None


class PublishTargetPayload(BaseModel):
    target_key: str
    name: str
    target_type: str = "m3"
    endpoint: str
    auth_type: str = "basic"
    auth_config: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    is_primary: bool = False
    is_active: bool = True
    project_policy: dict[str, Any] | None = None


class PublishTargetPatchPayload(BaseModel):
    target_key: str | None = None
    name: str | None = None
    target_type: str | None = None
    endpoint: str | None = None
    auth_type: str | None = None
    auth_config: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    is_primary: bool | None = None
    is_active: bool | None = None
    project_policy: dict[str, Any] | None = None


class TargetSyncExecutionPolicyPayload(BaseModel):
    policy: dict[str, Any] = Field(default_factory=dict)
    project_policy: dict[str, Any] | None = None
    expected_policy_revision: str | None = None


class ReleaseBatchPayload(BaseModel):
    name: str | None = None
    source_type: str = "data_sync"
    scope_type: str = "full"
    scope_config: dict[str, Any] = Field(default_factory=dict)
    target_ids: list[int] = Field(default_factory=list)
    namespace_id: int | None = None


class ReleasePreflightPayload(BaseModel):
    """数据同步批次（数据库目标等）的通用发布预检请求。

    与 ONN 一键同步预检共用同一检查链路与返回结构；
    数据库目标不解析 M3 目标、不做 M3 远端结构对比。
    """

    source_type: str = "data_sync"
    scope_type: str = "full"
    scope_config: dict[str, Any] = Field(default_factory=dict)
    namespace_id: int | None = None
    target_ids: list[int] = Field(default_factory=list)
    identity_conflict_policy: Literal["block", "exclude_conflicting_objects"] = "block"
    # 用户显式选择的本体版本（发布候选 id）；缺省使用最新已发布版本。
    release_candidate_id: int | None = None
    # 逐问题处理决定：code → block（默认，阻断）/ skip（跳过该问题涉及的部分继续同步）。
    issue_handling: dict[str, str] = Field(default_factory=dict)


class M3RelationPreviewPayload(BaseModel):
    source_id: str
    relation_name: str | None = None
    target_id: str | None = None
    target_pattern: str | None = None
    namespace: str | None = None
    direction: str = "out"
    max_hops: int = 1
    include_attributes: bool = True


class SyncRuntimeTuning(BaseModel):
    batch_size: int = Field(default=1000, ge=1, le=50000)
    max_parallelism: int = Field(default=1, ge=1, le=32)


class OnnSyncRunPayload(BaseModel):
    sync_mode: Literal['auto', 'full'] = 'auto'
    execution_tuning: SyncRuntimeTuning | None = None
    steps: list[str] = Field(default_factory=list)
    run_mode: str = "selected"
    namespace_id: int | None = None
    target_id: int | None = None
    # ontomap 口径由调用方显式选择：数据库目标必须用 passthrough（物理表名），
    # M3/ONN 目标才用 standard（/namespace/class 图谱路径）。未传时由后端按目标推断，
    # 兼容旧客户端。
    jsonrule_format: Literal["standard", "passthrough"] | None = None
    auth_header: str | None = None
    runtime_context_url: str | None = None
    # 一键同步默认保留可发布事实，并排除运行期才暴露的冲突对象及其关系。
    # 调用方仍可显式传 block，用于要求全有或全无的严格发布场景。
    identity_conflict_policy: Literal["block", "exclude_conflicting_objects"] = (
        "exclude_conflicting_objects"
    )
    # 数据步骤的作用域：只同步所选本体对象（关系自动跟随），空列表表示全部。
    selected_classes: list[str] = Field(default_factory=list)
    include_related_classes: bool = True
    # 每个所选对象的源数据行数上限（0/缺省表示不限制），用于快速验证。
    class_row_limits: dict[str, int] = Field(default_factory=dict)
    # 用户显式选择的本体版本（发布候选 id）；缺省使用最新已发布版本。
    release_candidate_id: int | None = None
    # 逐问题处理决定：code → block（默认，阻断）/ skip（跳过该问题涉及的部分继续同步）。
    issue_handling: dict[str, str] = Field(default_factory=dict)


class OnnSyncRowImpactPayload(BaseModel):
    """按需计算行级影响（新增/更新/删除）的请求体。"""

    target_id: int | None = None
    namespace_id: int | None = None
    # 指定对象类时额外返回该类的新增/更新/删除明细（分页）；不指定只返回各类计数。
    class_name: str | None = None
    offset: int = 0
    page_size: int = 50


class ManualExportPayload(BaseModel):
    namespace: str | None = None
    namespace_name: str | None = None
    namespace_id: int | None = None
    identity_conflict_policy: Literal["block", "exclude_conflicting_objects"] = "block"


class AnalyticsSemanticSyncPayload(BaseModel):
    project_id: int
    asset_type: str | None = None
    asset_ids: list[int] = Field(default_factory=list)
    target_id: int | None = None
    external_id: str | None = None
    dry_run: bool = False
    delete_remote: bool = False
    assets: list[dict[str, Any]] = Field(default_factory=list)


class AnalyticsSemanticPullPayload(BaseModel):
    project_id: int
    target_id: int | None = None
    asset_type: str | None = None
    assets: list[dict[str, Any]] = Field(default_factory=list)


class SmartQAExternalOntologySyncPayload(BaseModel):
    project_id: int
    ontology_id: int
    namespace: str
    target_id: int | None = None
    selected_identities: list[str] = Field(default_factory=list)
    remote_snapshot: dict[str, Any] | None = None


class SmartqaDomainEnsurePayload(BaseModel):
    """确保问数业务域存在（平台侧决定「为谁建、叫什么」，协议归 data-sync）。

    - ``auth_config`` 支持 ``{"tk": ...}`` 或 ``{"username","password"}``（后者由
      data-sync 走问数登录接口换 tk）；
    - ``domain_name`` 同名即复用（问数对同名域不做去重，必须 list 判重）。
    """

    endpoint: str
    auth_config: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    domain_name: str
    admin_login_code: str
    domain_desc: str = ""


class SmartqaDomainListPayload(BaseModel):
    endpoint: str
    auth_config: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)


class SmartqaDomainAvailablePayload(BaseModel):
    """列出**某账号在这套问数系统上可选的业务域**（只读；不回传 tk）。

    问数按「用户名 + 域」区分成员，同一账号可能在多个域里；同步前要让人选定落到哪个域，
    所以这里用「不带 domainId 登录」拿该账号自己的可选域（不需要 superAdmin 权限）。

    凭据口径与「测试连接」一致：``auth_config.password`` 留空时，若给了 ``target_id``
    （配合查询参数 ``project_id``）就**沿用该目标已保存的密码**；新增目标没有可回落对象，
    必须填写。浏览器永远拿不到已保存口令。
    """

    endpoint: str
    auth_config: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    target_id: int | None = None


__all__ = [
    "AnalyticsSemanticPullPayload",
    "AnalyticsSemanticSyncPayload",
    "BaseResponse",
    "M3RelationPreviewPayload",
    "ManualExportPayload",
    "OnnSyncRunPayload",
    "PublishTargetPatchPayload",
    "PublishTargetPayload",
    "ReleaseBatchPayload",
    "SmartQAExternalOntologySyncPayload",
    "SmartqaDomainAvailablePayload",
    "SmartqaDomainEnsurePayload",
    "SmartqaDomainListPayload",
    "TargetSyncExecutionPolicyPayload",
]
