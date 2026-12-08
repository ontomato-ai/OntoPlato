"""迁移包内的「稳定引用」改写。

平台内部到处用自增整数主键（``datasource_id``、``project_id``）互相引用，跨实例搬运时
这些数字必然失效。本模块负责在导出/导入两侧做**双向改写**：

- 导出：``datasource_id: 264`` → ``datasource_ref: "ds-3"``（包内稳定、可读、可追溯）
- 导入：``datasource_ref: "ds-3"`` → ``datasource_id: <目标实例新建的 id>``

为什么用 ``ds-<序号>`` 而不是数据源名字：名字不保证唯一、可能被改、可能含特殊字符；
序号 + 分区内的「引用 → 定义」映射表既稳定又便于人工核对。

**必须递归处理**：``datasource_id`` 出现在嵌套结构里（``source_refs[]``、
``source_fields[]``、``identity_rule``、``raw_payload``…），且未来可能出现在新的嵌套位置。
逐层写死路径早晚漏，所以这里做通用深遍历——这也是「留足余量」的一部分。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Sequence

#: 包内表示数据源引用的键名。
DATASOURCE_REF_KEY = "datasource_ref"

#: 平台内部表示数据源的键名。**本仓库存在两种拼写**：
#: ``ontology_field_mappings.datasource_id``（无下划线）与
#: ``table_schemas.data_source_id`` / ``physical_assets.data_source_id``（有下划线）。
#: 只认一种就会漏掉另一批（实测漏掉全部数据源表结构），所以两种都算数。
DATASOURCE_ID_KEY = "datasource_id"
DATASOURCE_ID_KEYS = ("datasource_id", "data_source_id")

#: 列表引用保持字段语义，不把 source_datasource_ids 合并为普通 datasource_ids。
DATASOURCE_ID_LIST_KEYS = {
    "datasource_ids": "datasource_refs",
    "source_datasource_ids": "source_datasource_refs",
}
DATASOURCE_REF_LIST_KEYS = {value: key for key, value in DATASOURCE_ID_LIST_KEYS.items()}

#: 导出时会被改名为 ``source_<key>`` 的「实例相关」键，避免导入后被误当成当前实例的值。
VOLATILE_SCOPE_KEYS = ("project_id",)


def datasource_ref_for(index: int) -> str:
    """按序号生成数据源引用（从 1 开始，便于人读）。"""
    return f"ds-{int(index)}"


def build_datasource_ref_map(datasource_ids: Sequence[int]) -> Dict[int, str]:
    """按数据源 id 升序分配稳定引用，保证同一项目多次导出结果一致。"""
    ordered = sorted({int(item) for item in datasource_ids if item is not None})
    return {datasource_id: datasource_ref_for(position) for position, datasource_id in enumerate(ordered, start=1)}


@dataclass
class RewriteStats:
    """改写过程中的留痕，供导出/导入报告使用。"""

    datasource_refs_written: int = 0
    datasource_refs_resolved: int = 0
    datasource_refs_unresolved: int = 0
    volatile_keys_renamed: int = 0
    unresolved_refs: List[str] = field(default_factory=list)
    unknown_datasource_ids: List[int] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "datasource_refs_written": self.datasource_refs_written,
            "datasource_refs_resolved": self.datasource_refs_resolved,
            "datasource_refs_unresolved": self.datasource_refs_unresolved,
            "volatile_keys_renamed": self.volatile_keys_renamed,
            "unresolved_refs": list(dict.fromkeys(self.unresolved_refs)),
            "unknown_datasource_ids": sorted(set(self.unknown_datasource_ids)),
        }


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def rewrite_for_export(
    payload: Any,
    *,
    id_to_ref: Mapping[int, str],
    binding_id_to_ref: Mapping[int, str] | None = None,
    stats: RewriteStats | None = None,
) -> Any:
    """导出方向：把内部 ``datasource_id`` 换成包内 ``datasource_ref``。

    - 认得出的 id → 换成引用；
    - 认不出的 id（悬空引用）→ 保留原始数字并记进 ``unknown_datasource_ids``，
      绝不静默丢掉——否则导入侧会以为「这里本来就没有数据源」。
    - ``project_id`` 改名为 ``source_project_id``，避免目标实例把它当成本实例的值。
    """
    tracker = stats if stats is not None else RewriteStats()
    payload = rewrite_binding_refs(payload, id_to_ref=binding_id_to_ref or {}, stats=tracker)
    return _export_walk(copy.deepcopy(payload), id_to_ref, tracker)


def _export_walk(node: Any, id_to_ref: Mapping[int, str], stats: RewriteStats) -> Any:
    if isinstance(node, list):
        return [_export_walk(item, id_to_ref, stats) for item in node]
    if not isinstance(node, dict):
        return node

    result: MutableMapping[str, Any] = {}
    for key, value in node.items():
        if key in DATASOURCE_ID_LIST_KEYS and isinstance(value, list):
            refs = []
            unknown = []
            for item in value:
                datasource_id = _coerce_int(item)
                ref = id_to_ref.get(datasource_id) if datasource_id is not None else None
                if ref:
                    refs.append(ref)
                    stats.datasource_refs_written += 1
                else:
                    unknown.append(item)
                    if datasource_id is not None:
                        stats.unknown_datasource_ids.append(datasource_id)
            result[DATASOURCE_ID_LIST_KEYS[key]] = refs
            if unknown:
                result[f"unresolved_{key}"] = unknown
            continue
        if key in DATASOURCE_ID_KEYS:
            datasource_id = _coerce_int(value)
            if datasource_id is None:
                # 空值原样保留，不产生无意义的引用。
                result[key] = value
                continue
            ref = id_to_ref.get(datasource_id)
            if ref:
                result[DATASOURCE_REF_KEY] = ref
                stats.datasource_refs_written += 1
            else:
                result[key] = datasource_id
                stats.unknown_datasource_ids.append(datasource_id)
            continue
        if key in VOLATILE_SCOPE_KEYS:
            result[f"source_{key}"] = _export_walk(value, id_to_ref, stats)
            stats.volatile_keys_renamed += 1
            continue
        result[key] = _export_walk(value, id_to_ref, stats)
    return dict(result)


def rewrite_for_import(
    payload: Any,
    *,
    ref_to_id: Mapping[str, int],
    binding_ref_to_id: Mapping[str, int] | None = None,
    stats: RewriteStats | None = None,
) -> Any:
    """导入方向：把包内 ``datasource_ref`` 解析成目标实例的数据源 id。

    - 解析得到 → 写 ``datasource_id``；
    - 解析不到 → 写 ``datasource_id: None``（下游 ``restore_field_mappings`` 会把它判为
      ``unresolved``，属于「如实暴露」而不是静默丢弃）；
    - ``source_project_id`` 丢弃（它描述的是源实例，不属于目标实例）。
    """
    tracker = stats if stats is not None else RewriteStats()
    payload = rewrite_binding_refs(payload, ref_to_id=binding_ref_to_id or {}, stats=tracker)
    return _import_walk(copy.deepcopy(payload), ref_to_id, tracker)


def _import_walk(node: Any, ref_to_id: Mapping[str, int], stats: RewriteStats) -> Any:
    if isinstance(node, list):
        return [_import_walk(item, ref_to_id, stats) for item in node]
    if not isinstance(node, dict):
        return node

    result: MutableMapping[str, Any] = {}
    for key, value in node.items():
        if key in DATASOURCE_REF_LIST_KEYS and isinstance(value, list):
            ids = []
            for item in value:
                ref = str(item or "").strip()
                target_id = ref_to_id.get(ref)
                if target_id is None:
                    stats.datasource_refs_unresolved += 1
                    stats.unresolved_refs.append(ref)
                else:
                    ids.append(int(target_id))
                    stats.datasource_refs_resolved += 1
            result[DATASOURCE_REF_LIST_KEYS[key]] = ids
            continue
        if key in DATASOURCE_ID_LIST_KEYS and isinstance(value, list):
            # 老包的裸 ID 列表不可借目标同号记录恢复；稳定引用同时出现时只认稳定引用。
            if DATASOURCE_ID_LIST_KEYS[key] not in node:
                result[key] = []
            if value:
                result[f"unresolved_{key}"] = copy.deepcopy(value)
                for item in value:
                    stats.datasource_refs_unresolved += 1
                    stats.unresolved_refs.append(f"{key}:{item}")
            continue
        if key.startswith("unresolved_") and key[len("unresolved_"):] in DATASOURCE_ID_LIST_KEYS:
            result[key] = copy.deepcopy(value)
            for item in value if isinstance(value, list) else [value]:
                stats.datasource_refs_unresolved += 1
                stats.unresolved_refs.append(f"{key}:{item}")
            continue
        if key in DATASOURCE_ID_KEYS:
            # 没有本次导入产出的稳定映射，任何裸整数都属于源实例；同号目标行也不能绑定。
            if DATASOURCE_REF_KEY not in node:
                result[key] = None
            if value is not None:
                result[f"source_{key}"] = copy.deepcopy(value)
                stats.datasource_refs_unresolved += 1
                stats.unresolved_refs.append(f"{key}:{value}")
            continue
        if key == DATASOURCE_REF_KEY:
            ref = str(value or "").strip()
            target_id = ref_to_id.get(ref)
            if target_id is None:
                result[DATASOURCE_ID_KEY] = None
                stats.datasource_refs_unresolved += 1
                if ref:
                    stats.unresolved_refs.append(ref)
            else:
                result[DATASOURCE_ID_KEY] = int(target_id)
                stats.datasource_refs_resolved += 1
            continue
        if key.startswith("source_") and key[len("source_"):] in VOLATILE_SCOPE_KEYS:
            # 源实例作用域信息不带进目标实例。
            continue
        result[key] = _import_walk(value, ref_to_id, stats)
    return dict(result)


def rewrite_project_path_prefix(value: Any, *, old_project_id: int, new_project_id: int) -> Any:
    """改写形如 ``268/data_access/datasource/x.xlsx``、``object://268/...`` 的项目前缀。

    文件型数据源的 ``config.file_path`` / ``object_key`` 把项目 id 编进了字符串路径，
    这不是外键、数据库不会帮忙改，导入后必须显式改写，否则会指向源项目的文件。
    """
    if not isinstance(value, str) or not value:
        return value
    old = str(int(old_project_id))
    new = str(int(new_project_id))

    if value == old:
        return new
    object_prefix = f"object://{old}/"
    if value.startswith(object_prefix):
        return f"object://{new}/" + value[len(object_prefix):]
    relative_prefix = f"{old}/"
    if value.startswith(relative_prefix):
        return f"{new}/" + value[len(relative_prefix):]
    return value


def iter_datasource_refs(payload: Any) -> Iterable[str]:
    """枚举 payload 里出现的全部 ``datasource_ref``（去重后按出现顺序）。"""
    seen: List[str] = []
    _collect_refs(payload, seen)
    return seen


def _collect_refs(node: Any, sink: List[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_refs(item, sink)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        if key in DATASOURCE_REF_LIST_KEYS and isinstance(value, list):
            for item in value:
                ref = str(item or "").strip()
                if ref and ref not in sink:
                    sink.append(ref)
            continue
        if key == DATASOURCE_REF_KEY:
            ref = str(value or "").strip()
            if ref and ref not in sink:
                sink.append(ref)
            continue
        _collect_refs(value, sink)


def collect_datasource_ids(payload: Any) -> List[int]:
    """枚举 payload 里出现的全部 ``datasource_id``（去重升序）。"""
    found: set[int] = set()
    _collect_ids(payload, found)
    return sorted(found)


def _collect_ids(node: Any, sink: set[int]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_ids(item, sink)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        if key in DATASOURCE_ID_LIST_KEYS and isinstance(value, list):
            for item in value:
                datasource_id = _coerce_int(item)
                if datasource_id is not None:
                    sink.add(datasource_id)
            continue
        if key in DATASOURCE_ID_KEYS:
            datasource_id = _coerce_int(value)
            if datasource_id is not None:
                sink.add(datasource_id)
            continue
        _collect_ids(value, sink)


__all__ = [
    "DATASOURCE_REF_KEY",
    "DATASOURCE_ID_KEY",
    "DATASOURCE_ID_KEYS",
    "DATASOURCE_ID_LIST_KEYS",
    "DATASOURCE_REF_LIST_KEYS",
    "VOLATILE_SCOPE_KEYS",
    "datasource_ref_for",
    "build_datasource_ref_map",
    "RewriteStats",
    "rewrite_for_export",
    "rewrite_for_import",
    "rewrite_project_path_prefix",
    "iter_datasource_refs",
    "collect_datasource_ids",
]


def rewrite_binding_refs(payload, *, id_to_ref=None, ref_to_id=None, stats=None):
    """未知源实例裸 ID 只留追溯；绝不使用目标实例同号记录。"""
    if isinstance(payload, list):
        return [rewrite_binding_refs(item, id_to_ref=id_to_ref, ref_to_id=ref_to_id, stats=stats) for item in payload]
    if not isinstance(payload, dict):
        return copy.deepcopy(payload)
    result = {}
    for key, value in payload.items():
        if key == "resource_binding_id":
            if ref_to_id is not None and "resource_binding_ref" in payload:
                result["source_resource_binding_id"] = value
                continue
            source_id = _coerce_int(value)
            ref = (id_to_ref or {}).get(source_id)
            if id_to_ref is not None and ref:
                result["resource_binding_ref"] = ref
            else:
                result["source_resource_binding_id"] = value
                result["resource_binding_id"] = None
                if stats is not None and value is not None:
                    stats.unresolved_refs.append(f"resource_binding_id:{value}")
            continue
        if key == "resource_binding_ref" and ref_to_id is not None:
            result["resource_binding_id"] = ref_to_id.get(str(value))
            if result["resource_binding_id"] is None and stats is not None:
                stats.unresolved_refs.append(f"resource_binding_ref:{value}")
            continue
        result[key] = rewrite_binding_refs(value, id_to_ref=id_to_ref, ref_to_id=ref_to_id, stats=stats)
    return result
