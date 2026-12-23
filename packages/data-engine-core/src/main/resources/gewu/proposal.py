"""DataGov direct_mapping_proposal -> non-persistent, single-table modeling input.

These functions only transform a supplied receipt. They cannot attest ownership:
the workshop checks current project, ontology, fields, permissions and revision
again before saving a draft. Do not accept a second source or an arbitrary URL.
"""
import json


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("缺少有效的来源或对象标识")
    return value


def parse(raw):
    proposal = json.loads(raw)
    if not isinstance(proposal, dict) or proposal.get("success") is not True:
        raise ValueError("需要成功的直映提案回执")
    scope = {key: proposal.get(key) for key in ("project_id", "ontology_id", "datasource_id")}
    if any(type(value) is not int or value < 1 for value in scope.values()):
        raise ValueError("提案项目、本体或来源无效")
    entities = proposal.get("entities")
    if not isinstance(entities, list) or not entities:
        raise ValueError("提案没有对象")
    tables, classes = {}, set()
    for entity in entities:
        table, name = text(entity["table_name"]), text(entity["class_name"])
        refs = entity["source_refs"]
        if table in tables or name in classes or not isinstance(refs, list) or len(refs) != 1:
            raise ValueError("直映对象或来源表不唯一")
        if refs[0]["datasource_id"] != scope["datasource_id"] or refs[0]["table_name"] != table:
            raise ValueError("对象与来源不匹配")
        attrs = entity["attributes"]
        if not isinstance(attrs, list) or not attrs:
            raise ValueError("对象没有属性")
        fields, keys = set(), set()
        for attr in attrs:
            field = text(attr["name_en"])
            key = text(attr.get("existing_attr_key") or field)
            if field in fields or key in keys or attr.get("mapping_type") != "direct":
                raise ValueError("字段重复或不是直映")
            fields.add(field)
            keys.add(key)
        tables[table] = entity
        classes.add(name)
    return scope, tables


def inspect_proposal(raw):
    scope, tables = parse(raw)
    return [{**scope, "table_name": table, "class_name": row["class_name"],
             "attribute_count": len(row["attributes"]),
             "identity_count": sum(a.get("is_identity") is True for a in row["attributes"]),
             "existing_count": sum(bool(a.get("existing_attr_key")) for a in row["attributes"])}
            for table, row in tables.items()]


def prepare_table(raw, table):
    scope, tables = parse(raw)
    if table not in tables:
        raise ValueError("所选表不在直映提案中")
    row = tables[table]
    ref = {"datasource_id": scope["datasource_id"], "table_name": table}
    name = row["class_name"]
    obj = {"class_name": name, "name_en": name, "name_zh": row.get("name_zh") or name,
           "table_name": table, "source_refs": [ref], "attributes": []}
    for a in row["attributes"]:
        field = a["name_en"]
        key = a.get("existing_attr_key") or field
        obj["attributes"].append({
            "name_en": key, "name_zh": a.get("name_zh") or field,
            "is_identity": a.get("is_identity") is True, "governance_type": text(a["governance_type"]),
            "source_field_refs": {**ref, "field_name": field, "mapping_type": "direct"},
        })
    if row.get("identity_rule"):
        obj["identity_rule"] = row["identity_rule"]
    if row.get("primary_keys"):
        fields = {a["name_en"] for a in row["attributes"]}
        if not isinstance(row["primary_keys"], list) or not all(k in fields for k in row["primary_keys"]):
            raise ValueError("身份字段不在来源表中")
        obj["identity_columns"] = row["primary_keys"]
    return {**scope, "saved": False, "payload": {"objects": [obj], "include_relationships": False}}
