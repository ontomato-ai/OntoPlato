"""批量更新工具 skill_keys：把已合并进 ontology_modeling 的专项 skill 引用归一化。

专项 skill（object/relationship/domain/domain-driven）已 deprecated 并删除，
工具 skill_keys 里对它们的引用应统一为 ontology_modeling（若已含则直接移除专项引用）。
direct_mapping 已拆回独立 Skill（ontology-direct-mapping），不在归一化范围。
"""

import json
from pathlib import Path

SPECIALIZED = {
    "ontology_object_modeling",
    "ontology_relationship_modeling",
    "ontology_domain_modeling",
    "ontology_domain_driven_modeling",
}
TARGET = "ontology_modeling"


def normalize_skill_keys(keys):
    if not isinstance(keys, list):
        return keys
    normalized = []
    for key in keys:
        key = str(key).strip()
        if not key:
            continue
        if key in SPECIALIZED:
            if TARGET not in normalized:
                normalized.append(TARGET)
            continue
        if key not in normalized:
            normalized.append(key)
    return normalized


def main():
    tools_root = Path("tools")
    changed = []
    # 1) 工具 metadata.json
    for tool_dir in sorted(tools_root.iterdir()):
        if not tool_dir.is_dir() or tool_dir.name.startswith("_"):
            continue
        p = tool_dir / "metadata.json"
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        keys = data.get("skill_keys")
        if not isinstance(keys, list):
            continue
        normalized = normalize_skill_keys(keys)
        if normalized != keys:
            data["skill_keys"] = normalized
            p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            changed.append(f"tools/{tool_dir.name}/metadata.json")
    # 2) tool_registry.json
    registry_path = tools_root / "_meta" / "tool_registry.json"
    if registry_path.exists():
        reg = json.loads(registry_path.read_text(encoding="utf-8"))
        reg_changed = False
        for item in reg.get("tools", []):
            if not isinstance(item, dict):
                continue
            keys = item.get("skill_keys")
            if not isinstance(keys, list):
                continue
            normalized = normalize_skill_keys(keys)
            if normalized != keys:
                item["skill_keys"] = normalized
                reg_changed = True
        if reg_changed:
            registry_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
            changed.append("tools/_meta/tool_registry.json")
    print("changed files:")
    for c in changed:
        print(f"  {c}")
    print(f"TOTAL: {len(changed)}")


if __name__ == "__main__":
    main()
