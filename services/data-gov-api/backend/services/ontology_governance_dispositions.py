"""本体治理待办的「忽略」处置：唯一事实源（读写 / 泛化作用域 / 动态剪枝）。

口径（2026-09-21 用户拍板，**泛化**，不针对某一类问题）：
- 用户在本体治理待办里点「忽略」= 已经知晓并接受这个问题 → **任何地方都不再阻断**
  （治理待办计数与发布就绪 `can_publish`、人工建模就绪度、发布预检、数据同步计划），
  最多保留一条提示。忽略不改变事实，只改变"要不要拦住你"。
- 忽略记录带**作用域**：忽略时把这条问题当时覆盖的规则 / 属性 / 关系 / 来源字段记成
  `waiver_tokens`，各处阻断项按**自己的事实**算出同样的 token 再比对——只看作用域，
  不看问题代码，所以任何一类阻断项（样例试跑、缺映射、关系未验证、身份规则、质量发现…）
  一视同仁；只豁免这一批，不能一票全免。
- 作用域粒度**互斥**：字段级 `source:<ds>.<表>.<字段>` / 表级 `source_table:<ds>.<表>` /
  数据源级 `datasource:<id>` 三者只在**没有更细作用域**时才向上落一级——忽略"某数据源没识别完"
  不会顺手豁免该数据源某个字段的映射问题（2026-09-21 ④）。
- 忽略记录**不固化**：问题不再存在（本体/规则改了）时记录一起消失（按当前问题清单剪枝）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, Mapping, Sequence, Tuple

logger = logging.getLogger(__name__)

DISPOSITION_CONFIG_KEY = "workbench_issue_dispositions"

# 作用域 token 的字段 → 前缀。两处（忽略时的 issue 事实、检查时的 blocker 事实）共用
# 同一套推导，保证「同一件事」推出同一个 token。
# 注意：只认**作用域事实**（规则 id / 关系 key / 对象.属性 / 来源字段），不认 issue 上的
# 「定位字段」（ontology_object_key / attribute_key 只是给按钮用的导航信息）——否则一条
# 属性级问题被忽略会顺带豁免整个对象的全部问题（over-broad）。
_TOKEN_FIELDS: tuple[tuple[str, str], ...] = (
    ("mapping_definition_id", "mapping"),
    ("mapping_id", "mapping"),
    ("relationship_key", "relationship"),
    # 质量发现（GovernanceQualityFinding）的处置也进同一张表：按 finding id 立作用域
    ("finding_id", "finding"),
    ("quality_finding_id", "finding"),
)

# 结构化作用域字段（展示标签以外的**机器可读**作用域事实）。
# 治理待办（`ontology_workbench_quality._issue`）与发布/同步阻断项（`_issue` 的 details、
# 覆盖率明细…）必须用同一批字段名承载同一个问题的覆盖面，token 才能对齐——
# 2026-09-21 真机缺陷：治理待办里忽略「源字段未完成建模」后同步预检仍阻断，因为待办侧的
# 作用域只有展示标签（`targets` = "数据源 · 表 · N 个字段"），
# `blocker_tokens` 推不出任何 token，`is_waived` 永远为假。
_SCOPE_SOURCE_FIELD_FIELDS: tuple[str, ...] = (
    "scope_source_fields",
    "source_field_targets",
    "missing_field_examples",
)
_SCOPE_ENTITY_KEY_FIELDS: tuple[str, ...] = ("scope_entity_keys", "entity_keys")
_SCOPE_RELATIONSHIP_KEY_FIELDS: tuple[str, ...] = (
    "scope_relationship_keys",
    "relationship_keys",
)
# `target_type` 明确指向实体/关系/属性/规则时，标量 `target` 本身就是作用域键
# （`_issue(code, ..., target_type="entity", target=entity_key)` 的形状）。
# 只有**确定是作用域**的类型才推导：`field_mapping`/`ontology` 的 target 是本体 id 数字，
# 推成 token 会误豁免一整片问题（over-broad），一律不认。
_TARGET_TYPE_SCOPE_PREFIXES: dict[str, str] = {
    "entity": "entity",
    "object": "entity",
    "ontology_entity": "entity",
    "relationship": "relationship",
    "relation": "relationship",
    "attribute": "attribute",
    "property": "attribute",
    "mapping": "mapping",
    "mapping_rule": "mapping",
    "mapping_definition": "mapping",
    # 业务域：`_issue("empty_domain", target_type="domain", target=domain_key)` 的 target 是
    # **域 key**（字符串，稳定），可以安全当作用域（2026-09-21 ④）。
    # ⚠️ 不要给 `datasource` 加前缀映射：完成校验的 `source_schema_recognition_incomplete`
    # 用的是 `target_type="datasource"` + **`target=project_id`**（不是数据源 id），
    # 推出来会变成 `datasource:<项目 id>`，与真实数据源 id 撞号 → 一条忽略误豁免一整个数据源。
    # 数据源级作用域一律走显式的 `scope_datasource_ids` / 无细作用域时的标量 `datasource_id`。
    "domain": "domain",
}


def partition_by_waiver(
    items: Sequence[Any],
    waiver_tokens: Iterable[str] | None,
) -> Tuple[list[Any], list[Any]]:
    """把阻断项按「已被用户忽略的作用域」拆成 (仍然阻断, 已忽略) 两组。

    唯一入口：发布预检、同步预检、同步计划、就绪度都走它，保证"待办里忽略过 = 这里不阻断"。
    """

    blocking: list[Any] = []
    waived: list[Any] = []
    for item in items or []:
        if is_waived(waiver_tokens, item if isinstance(item, Mapping) else None):
            waived.append(item)
        else:
            blocking.append(item)
    return blocking, waived


def _text(value: Any) -> str:
    return str(value or "").strip()


def _add_attribute(tokens: set[str], owner: Any, attribute: Any) -> None:
    owner_text = _text(owner)
    attribute_text = _text(attribute)
    if not attribute_text:
        return
    tokens.add(f"attribute:{owner_text}.{attribute_text}" if owner_text else f"attribute:{attribute_text}")


def blocker_tokens(facts: Mapping[str, Any] | None) -> set[str]:
    """从一条阻断项/问题事实推导作用域 token（泛化：规则 / 关系 / 属性 / 对象 / 来源字段）。

    同时认两种真实形状（2026-09-21 归一化）：
    1. **治理待办/发布阻断项**：`mapping_definition_id` / `mapping_targets` / `attribute_targets` /
       `relationships` / `targets` / `table_name`+`field_name`+`datasource_id`；
    2. **完成校验/同步预检的 `_issue`**：结构化事实在 `details` 里（`missing_field_examples` 等），
       或 `target_type` + 标量 `target`（entity/relationship/attribute/mapping）。
    两边对同一个问题必须推出同一批 token，否则"待办已忽略、同步仍拦住"。
    """

    data = facts if isinstance(facts, Mapping) else {}
    details = data.get("details") if isinstance(data.get("details"), Mapping) else {}
    scopes: tuple[Mapping[str, Any], ...] = (data, details)
    tokens: set[str] = set()

    def add(prefix: str, value: Any) -> None:
        text = _text(value)
        if text:
            tokens.add(f"{prefix}:{text}")

    def add_table_field(owner: Mapping[str, Any], object_key: str = "") -> None:
        # 来源字段（数据源 · 表 · 字段）：datasource_id 参与，避免同名表误豁免
        table = _text(owner.get("table_name"))
        field = _text(owner.get("field_name"))
        if table and field:
            tokens.add(f"source:{_text(owner.get('datasource_id'))}.{table}.{field}")
            _add_attribute(tokens, object_key, field)

    for scope in scopes:
        for field, prefix in _TOKEN_FIELDS:
            add(prefix, scope.get(field))
        object_key = _text(scope.get("ontology_object_key"))

        # 规则级明细：mapping_definition_id（规则）+ 它落在哪个对象的哪个属性
        for item in scope.get("mapping_targets") or []:
            if not isinstance(item, Mapping):
                continue
            add("mapping", item.get("mapping_definition_id") or item.get("mapping_id"))
            _add_attribute(
                tokens,
                item.get("entity_key") or object_key,
                item.get("attribute_key"),
            )

        # 属性级明细（缺映射等阻断项用的是 attribute_targets）
        for item in scope.get("attribute_targets") or []:
            if not isinstance(item, Mapping):
                continue
            _add_attribute(
                tokens,
                item.get("entity_key") or object_key,
                item.get("attribute_key"),
            )

        # 关系级明细
        for item in scope.get("relationships") or []:
            if isinstance(item, Mapping):
                add("relationship", item.get("relationship_key"))

        # 明细标签：含「.」的是「对象.属性」，不含的是对象 key（身份/结构类问题的 targets）
        for item in scope.get("targets") or []:
            text = _text(item)
            if not text or text.startswith(("mapping:", "relationship:")):
                continue
            tokens.add(f"attribute:{text}" if "." in text else f"entity:{text}")

        add_table_field(scope, object_key)

        # 来源字段清单（覆盖率类问题的机器可读明细，两边共用同一批表/字段）
        for field_name in _SCOPE_SOURCE_FIELD_FIELDS:
            for item in scope.get(field_name) or []:
                if isinstance(item, Mapping):
                    add_table_field(item, object_key)
        for field_name in _SCOPE_ENTITY_KEY_FIELDS:
            for item in scope.get(field_name) or []:
                add("entity", item)
        for field_name in _SCOPE_RELATIONSHIP_KEY_FIELDS:
            for item in scope.get(field_name) or []:
                add("relationship", item)

        # `_issue` 形状：只有确定是作用域类型的 target_type 才认标量 target
        prefix = _TARGET_TYPE_SCOPE_PREFIXES.get(
            _text(scope.get("target_type")).strip().lower()
        )
        if prefix:
            target = _text(scope.get("target"))
            if target:
                if prefix == "attribute":
                    _add_attribute(tokens, object_key, target)
                else:
                    add(prefix, target)

    # 来源层级作用域（表级 / 数据源级）——**只在没有更细作用域时补**（2026-09-21 ④）。
    # 为什么互斥：一条已经有实体/规则/字段作用域的问题，如果也推出表级/数据源级 token，
    # 用户"忽略这一个字段的问题"就会顺带豁免整张表/整个数据源（over-broad）；反过来，
    # "某数据源没识别完 / 某张表解析不了"这类问题本身就没有字段作用域可用，
    # 只能靠表级/数据源级 token 才能被忽略（此前它们推不出 token → 忽略后别处仍拦）。
    # 显式 `scope_datasource_ids`（多家数据源）不受该守卫限制：它是**刻意的**数据源级作用域。
    for scope in scopes:
        for item in scope.get("scope_datasource_ids") or []:
            add("datasource", item)
        # 显式表级作用域（覆盖率聚合项等）：`source_table:<数据源>.<表>`，字段明细被截断/为空时
        # 仍能被"忽略某张表没建模"命中（2026-09-21 ⑦ 收口）。
        for item in scope.get("scope_source_tables") or []:
            if not isinstance(item, Mapping):
                continue
            table_name = _text(item.get("table_name"))
            if not table_name:
                continue
            datasource_id = _text(item.get("datasource_id"))
            tokens.add(
                f"source_table:{datasource_id}.{table_name}"
                if datasource_id
                else f"source_table:{table_name}"
            )
    if not tokens:
        for scope in scopes:
            datasource_id = _text(scope.get("datasource_id"))
            table_name = _text(scope.get("table_name"))
            if table_name:
                tokens.add(
                    f"source_table:{datasource_id}.{table_name}"
                    if datasource_id
                    else f"source_table:{table_name}"
                )
                break
            if datasource_id:
                tokens.add(f"datasource:{datasource_id}")
                break

    # 无细作用域的"整类问题"（missing_domains / missing_field_mappings …）：它们**没有任何
    # 实体/规则/字段作用域**，上面所有规则都推不出 token ⇒ 用户在待办里点了「忽略」、记录也存了，
    # 但 `is_waived` 恒为假、发布/同步门禁继续拦（2026-10-16 审计："UI 显示已忽略、门禁永远拦住"，
    # 与 2026-09-21 那条同类，只是方向相反）。
    # 兜底规则与上面表级/数据源级**同一守卫**：只在**没有更细作用域**时，按**问题种类**给
    # `ontology_issue:<code>`。两侧用同一批 code（`adapters/ontology._issue` 的 `code` 与
    # `ontology_workbench_quality` 聚合项的 `issue_kind`/`kind`），所以同一条问题在待办侧与
    # 门禁侧推出同一个 token。
    # 粒度是"某类问题"，不是 `ontology:<id>` 那种一票全免；有细作用域时绝不补这个粗 token。
    if not tokens:
        for scope in scopes:
            code = _text(scope.get("code")) or _text(scope.get("issue_kind")) or _text(scope.get("kind"))
            if code:
                tokens.add(f"ontology_issue:{code}")
                break

    return tokens


def is_waived(waiver_tokens: Iterable[str] | None, facts: Mapping[str, Any] | None) -> bool:
    """这条阻断项是否落在「已被用户忽略」的作用域里。"""

    if isinstance(facts, Mapping) and (facts.get('code') or facts.get('issue_kind')) == 'mapping_rule_dry_run_provenance_unverified':
        return False  # A waiver cannot convert a caller preview into controlled evidence.
    waived = {_text(item) for item in (waiver_tokens or []) if _text(item)}
    if not waived:
        return False
    return bool(blocker_tokens(facts) & waived)


def normalize_dispositions(raw: Any) -> Dict[str, Dict[str, Any]]:
    """项目配置里的处置表归一化：只保留 ignored 且结构合法的条目。"""

    if not isinstance(raw, Mapping):
        return {}
    normalized: Dict[str, Dict[str, Any]] = {}
    for key, value in raw.items():
        issue_key = _text(key)
        if not issue_key or not isinstance(value, Mapping):
            continue
        if _text(value.get("status")).lower() != "ignored":
            continue
        item = dict(value)
        item["waiver_tokens"] = sorted({
            _text(token) for token in (item.get("waiver_tokens") or []) if _text(token)
        })
        normalized[issue_key] = item
    return normalized


def build_disposition(
    issue: Mapping[str, Any],
    *,
    note: str = "",
    user_id: int | None = None,
    at: str = "",
) -> Dict[str, Any]:
    """把「这条问题的忽略处置」记成一条记录（含作用域快照）。"""

    return {
        "status": "ignored",
        "note": _text(note),
        "by": user_id,
        "at": at,
        "issue_kind": _text(issue.get("issue_kind")),
        "title": _text(issue.get("title")),
        "waiver_tokens": sorted(blocker_tokens(issue)),
    }


def ignored_tokens(dispositions: Mapping[str, Any] | None) -> set[str]:
    """全部忽略记录的作用域并集（各阻断点据此豁免）。"""

    tokens: set[str] = set()
    for item in normalize_dispositions(dispositions).values():
        tokens.update(item.get("waiver_tokens") or [])
    return tokens


def prune_dispositions(
    dispositions: Mapping[str, Any] | None,
    *,
    current_issue_keys: Iterable[str],
) -> Tuple[Dict[str, Dict[str, Any]], list[str]]:
    """丢掉「问题已经不存在」的忽略记录，返回 (保留的处置, 被清掉的 issue_key)。

    动态口径：问题还在 → 忽略照旧生效；问题没了（本体/规则变了）→ 记录一起消失，
    下次出现同类问题必须重新确认，不会因为一条旧记录被静默放过。
    """

    current = {_text(key) for key in (current_issue_keys or [])}
    kept: Dict[str, Dict[str, Any]] = {}
    removed: list[str] = []
    for issue_key, item in normalize_dispositions(dispositions).items():
        if issue_key in current:
            kept[issue_key] = item
        else:
            removed.append(issue_key)
    return kept, sorted(removed)


async def load_dispositions(db: Any, *, project_id: int) -> Dict[str, Dict[str, Any]]:
    """读项目上的忽略处置表（唯一入口，别再各自读 project.config）。"""

    from sqlalchemy import select

    from app.models import Project

    project = (
        await db.execute(select(Project).where(Project.id == int(project_id)))
    ).scalar_one_or_none()
    config = project.config if project is not None and isinstance(project.config, dict) else {}
    return normalize_dispositions(config.get(DISPOSITION_CONFIG_KEY))


async def load_ignored_waiver_tokens(db: Any, *, project_id: int) -> set[str]:
    """读忽略作用域（发布/同步/就绪度的豁免依据）。

    读不到就按「没有忽略」处理（保守：该阻断的继续阻断）——一次配置读取失败绝不能
    把发布或同步静默放行；异常只记日志，不让发布链路 500。
    """

    try:
        return ignored_tokens(await load_dispositions(db, project_id=project_id))
    except Exception as exc:  # noqa: BLE001 - 豁免是可选增强，读不到按未忽略处理
        logger.warning("读取治理待办忽略处置失败，按未忽略处理：%s", exc)
        return set()


async def save_dispositions(
    db: Any,
    *,
    project_id: int,
    dispositions: Mapping[str, Any] | None,
    commit: bool = True,
) -> Dict[str, Dict[str, Any]]:
    from sqlalchemy import select

    from app.models import Project

    project = (
        await db.execute(select(Project).where(Project.id == int(project_id)))
    ).scalar_one_or_none()
    if project is None:
        return {}
    config = dict(project.config) if isinstance(project.config, dict) else {}
    normalized = normalize_dispositions(dispositions)
    if normalized:
        config[DISPOSITION_CONFIG_KEY] = normalized
    else:
        config.pop(DISPOSITION_CONFIG_KEY, None)
    project.config = config
    if commit:
        await db.commit()
    return normalized


async def set_disposition_status(
    db: Any,
    *,
    project_id: int,
    issue_key: str,
    status: str,
    issue: Mapping[str, Any] | None = None,
    note: str = "",
    user_id: int | None = None,
    at: str = "",
) -> Dict[str, Dict[str, Any]]:
    """忽略（记录作用域）或重新打开（删除记录）。"""

    dispositions = await load_dispositions(db, project_id=project_id)
    key = _text(issue_key)
    if not key:
        return dispositions
    if _text(status).lower() == "ignored":
        dispositions[key] = build_disposition(issue or {}, note=note, user_id=user_id, at=at)
    else:
        dispositions.pop(key, None)
    return await save_dispositions(db, project_id=project_id, dispositions=dispositions)


async def prune_stale_dispositions(
    db: Any,
    *,
    project_id: int,
    current_issue_keys: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    """按当前问题清单清理失效忽略记录；真的清掉了才写库。"""

    dispositions = await load_dispositions(db, project_id=project_id)
    if not dispositions:
        return {}
    kept, removed = prune_dispositions(dispositions, current_issue_keys=current_issue_keys)
    if not removed:
        return kept
    return await save_dispositions(db, project_id=project_id, dispositions=kept)


def drop_waiver_tokens(
    dispositions: Mapping[str, Any] | None,
    *,
    dropped_tokens: Iterable[str],
    dropped_token_prefixes: Iterable[str] = (),
) -> Tuple[Dict[str, Dict[str, Any]], list[str]]:
    """**实体被删除时**精准清掉指向它的忽略记录（纯函数）。

    背景（用户 2026-10-16：删除/回退后残留要特别注意）：忽略记录按作用域 token 存
    （`entity:<对象>` / `attribute:<对象>.<属性>` / `relationship:<关系>` /
    `source:<数据源>.<表>.<字段>` …）。**通用剪枝只在"质量摘要重算"时发生**，而发布/同步门禁
    （`load_ignored_waiver_tokens`）读的是未剪枝的原始记录 ⇒ 删掉再建同名对象/属性后，
    旧豁免会**静默压掉新问题**（与 2026-09-21 定的"问题没了记录一起消失、下次必须重新确认"相反）。

    这里只做"删除动作已知的那部分"：把命中 `dropped_tokens`（精确）或
    `dropped_token_prefixes`（如删对象时的 `attribute:<对象>.`）的 token 从记录里摘掉；
    一条记录若还有其它作用域 token 就保留（只是少了被删实体的那部分），全被摘空才丢整条记录。
    """

    drop = {_text(token) for token in (dropped_tokens or []) if _text(token)}
    prefixes = tuple(_text(prefix) for prefix in (dropped_token_prefixes or []) if _text(prefix))
    kept: Dict[str, Dict[str, Any]] = {}
    removed_keys: list[str] = []
    for issue_key, item in normalize_dispositions(dispositions).items():
        record = dict(item)
        tokens = [str(token) for token in (record.get("waiver_tokens") or []) if str(token)]
        remaining = [
            token
            for token in tokens
            if token not in drop and not any(token.startswith(prefix) for prefix in prefixes)
        ]
        if tokens and not remaining:
            removed_keys.append(issue_key)
            continue
        if remaining != tokens:
            record["waiver_tokens"] = remaining
        kept[issue_key] = record
    return kept, sorted(removed_keys)


async def purge_dispositions_for_deleted_targets(
    db: Any,
    *,
    project_id: int,
    dropped_tokens: Iterable[str] = (),
    dropped_token_prefixes: Iterable[str] = (),
) -> list[str]:
    """删除动作收尾调用：清掉指向被删实体的忽略记录（没有变化就不写库，commit 交给调用方）。"""

    dispositions = await load_dispositions(db, project_id=project_id)
    if not dispositions:
        return []
    kept, removed = drop_waiver_tokens(
        dispositions,
        dropped_tokens=dropped_tokens,
        dropped_token_prefixes=dropped_token_prefixes,
    )
    if not removed and kept == dispositions:
        return []
    await save_dispositions(db, project_id=project_id, dispositions=kept, commit=False)
    return removed


__all__ = [
    "DISPOSITION_CONFIG_KEY",
    "blocker_tokens",
    "build_disposition",
    "ignored_tokens",
    "is_waived",
    "load_dispositions",
    "load_ignored_waiver_tokens",
    "normalize_dispositions",
    "partition_by_waiver",
    "prune_dispositions",
    "prune_stale_dispositions",
    "save_dispositions",
    "set_disposition_status",
]
