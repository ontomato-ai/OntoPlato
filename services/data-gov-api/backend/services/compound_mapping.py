"""顺序转换契约及同一行多字段输入绑定。"""
import ast
from copy import deepcopy

from services.mapping_operator_contract import normalize_operator_params


OPERATORS = frozenset({
    "clean", "type_cast", "date_format", "json_extract", "regex_extract",
    "enum_map", "lookup_map", "classify", "expression", "null_normalize", "split",
})


ROW_OPERATORS = ("concat", "coalesce", "date_diff")


def is_composite_lookup_step(step):
    return (isinstance(step, dict) and step.get("type") == "lookup_map"
            and isinstance(step.get("params"), dict) and isinstance(step["params"].get("match_fields"), list) and len(step["params"]["match_fields"]) > 1)


def normalize_compound_steps(raw, *, extraction_profile=None, sources=()):
    if not isinstance(raw, list) or not 2 <= len(raw) <= 8:
        raise ValueError("组合转换需要 2 至 8 个顺序步骤")
    source_keys = list(dict.fromkeys(
        (source.get("datasource_id"), source.get("table_name"), source.get("field_name"))
        for source in sources
    ))
    first_type = raw[0].get("type") if isinstance(raw[0], dict) else None
    multi_input = len(source_keys) > 1
    if multi_input:
        datasource_id, table_name, _ = source_keys[0]
        if not datasource_id or not table_name or any(
            (ds, table) != (datasource_id, table_name) or not str(field or "").strip()
            for ds, table, field in source_keys
        ):
            raise ValueError("组合转换的多个来源字段必须属于同一数据源的同一张表")
        if first_type not in ROW_OPERATORS and not is_composite_lookup_step(raw[0]):
            raise ValueError("多个来源字段需要以拼接、兜底取值、日期差或复合键查表作为首步")
    steps = []
    for index, step in enumerate(raw, 1):
        if isinstance(step, dict) and step.get('type') == 'trim' and step.get('params', {}) == {}:
            step = {'type': 'clean', 'params': {'operation': 'trim', 'target': 'both'}}
        if isinstance(step, dict) and (step.get("type") in ROW_OPERATORS or is_composite_lookup_step(step)):
            if index != 1 or not multi_input:
                raise ValueError("多字段取值仅可作为同一行多字段组合转换的首步")
            kind, params = step["type"], step.get("params", {})
            fields = [{"table_name": table_name, "field_name": field} for _, _, field in source_keys]
            if kind in {"date_diff", "lookup_map"}:
                normalized = normalize_operator_params(kind, deepcopy(params))
                if normalized["fields"] != fields:
                    raise ValueError("首步字段必须与已绑定来源及其顺序一致")
                steps.append({"type": kind, "params": normalized})
                continue
            if (not isinstance(params, dict) or params.get("fields") != fields
                    or set(params) - ({"fields", "separator"} if kind == "concat" else {"fields"})
                    or not isinstance(params.get("separator", ""), str)):
                raise ValueError("首步字段必须与已绑定来源及其顺序一致，拼接分隔符须为文本")
            steps.append({"type": kind, "params": deepcopy(params)})
            continue
        if isinstance(step, dict) and step.get("type") == "llm_structuring":
            if index != 1 or not extraction_profile or step.get("params", {}) != {}:
                raise ValueError("文本抽取须是第一步，并引用该字段的已保存抽取配置")
            steps.append({"type": "llm_structuring", "params": {}})
            continue
        if not isinstance(step, dict) or not isinstance(step.get("type"), str) or step["type"] not in OPERATORS:
            raise ValueError(f"第 {index} 步的转换类型不受支持")
        kind = step["type"]
        params = step.get("params", {})
        if not isinstance(params, dict):
            raise ValueError(f"第 {index} 步的参数必须是对象")
        if kind == "expression":
            formula = params.get("expression")
            if not isinstance(formula, str) or not formula.strip() or params.get("variables"):
                raise ValueError(f"第 {index} 步需要仅引用上一步 value 的表达式")
            try:
                tree = ast.parse(formula, mode="eval")
            except SyntaxError as exc:
                raise ValueError(f"第 {index} 步表达式语法错误") from exc
            allowed = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp,
                       ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd)
            if any(not isinstance(node, allowed) or (isinstance(node, ast.Name) and node.id != "value") for node in ast.walk(tree)):
                raise ValueError(f"第 {index} 步表达式只允许引用 value 并执行算术")
        if kind == "lookup_map":
            table_keys = {"datasource_id", "table", "schema_name", "table_ref", "match_field", "match_fields", "return_field"}
            if table_keys.intersection(params):
                if (set(params) - (table_keys | {"default", "cardinality"})
                        or not {"datasource_id", "table", "return_field"} <= params.keys()):
                    raise ValueError(f"第 {index} 步需要完整单键查表配置，不能与内联字典混用")
            elif set(params) - {"mapping", "default"} or not isinstance(params.get("mapping"), dict) or not params["mapping"]:
                raise ValueError(f"第 {index} 步需要非空内联字典或完整单键查表配置")
        if kind == "split" and (not isinstance(params.get("separator"), str) or not params["separator"]
                                or type(params.get("index")) is not int or params["index"] < 0):
            raise ValueError(f"第 {index} 步需要分隔符和非负位置")
        try:
            normalized = normalize_operator_params(kind, deepcopy(params), allow_nested_lookup=False)
        except ValueError as exc:
            raise ValueError(f"第 {index} 步 {exc}") from exc
        steps.append({"type": kind, "params": normalized})
    return steps
