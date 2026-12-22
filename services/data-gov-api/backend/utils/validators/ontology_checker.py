"""本体验证器 - 12 条核心原则完整实现"""
import re
from typing import Dict, List, Any, Tuple, Set, Optional
from collections import defaultdict
from services.ontology_field_disposition_review import NAME, DESCRIPTION, snapshot_disposition
from app.log_config import get_logger
from services.ontology_relationship_contract import (
    has_relationship_materialization_driver_table,
    requires_relationship_materialization,
)
from services.ontology_enum_contract import (
    detect_enum_value_evidence,
    validate_enum_description,
)
from services.ontology_governance_v2 import review_ontology_governance

logger = get_logger(__name__)


class OntologyChecker:
    """P03/P04/P11 验证当前结构；其余九项只记录复核依据，不自动判定业务语义。"""

    # `scored=True` 只表示“存在可确定性判断的错误，并能阻断该原则”。
    # 业务边界、语义强度、簇规模等只能给复核线索，不能因为一个代理阈值把模型判失败。
    PRINCIPLES = [
        {"id": 1, "name": "业务实体优先", "required": False, "scored": False,
         "description": "按业务身份、职责、生命周期和路径判断对象边界；来源表数量仅作复核线索"},
        {"id": 2, "name": "奥卡姆剃刀", "required": False, "scored": False,
         "description": "字段重叠率仅作复核线索，不是合并/拆分的硬门槛"},
        {"id": 3, "name": "无双向关系", "required": True, "scored": True,
         "description": "禁止缺少独立依据的反向镜像关系；显式反向语义和独立来源路径可并存"},
        {"id": 4, "name": "关系语义优先", "required": True, "scored": True,
         "description": "谓词必须满足确定性纯谓词格式，不能拼接端点或使用非法字符"},
        {"id": 5, "name": "强语义关系", "required": False, "scored": False,
         "description": "强/中/弱关系与路径需要业务依据；关键词只能提示复核"},
        {"id": 6, "name": "属性归并", "required": False, "scored": False,
         "description": "码表是否内嵌取决于语义内聚性，不能仅按属性数量判断"},
        {"id": 7, "name": "关系显性化", "required": False, "scored": False,
         "description": "业务关系需要显式定义；是否具备物化驱动表属于执行层检查"},
        {"id": 8, "name": "与上游一致", "required": False, "scored": False,
         "description": "术语和语义应与知识与业务依据一致；名称相似率不能代替语义判断"},
        {"id": 9, "name": NAME, "required": False, "scored": False,
         "description": DESCRIPTION},
        {"id": 10, "name": "本体簇规模", "required": False, "scored": False,
         "description": "不设每个簇至少 3 个对象的固定门槛"},
        {"id": 11, "name": "对象技术键唯一", "required": True, "scored": True,
         "description": "只验证当前本体内的对象技术键唯一；不证明跨版本稳定性或引用完整性"},
        {"id": 12, "name": "状态与类型分离", "required": False, "scored": False,
         "description": "状态通常作为属性；有独立身份和生命周期的历史事实可独立建模"},
    ]

    # 推导关系关键词（应被过滤）
    DERIVED_RELATION_KEYWORDS = [
        "derived", "computed", "calculated", "inferred",
        "ref_id", "_ref", "_fk", "link_to"
    ]

    # 码表字段关键词（应内嵌）
    CODE_TABLE_KEYWORDS = [
        "_type", "_status", "_code", "_name", "_text",
        "_category", "_label", "_state"
    ]

    # 状态字段关键词
    STATUS_KEYWORDS = [
        "status", "state", "状态", "状态码",
        "is_active", "is_deleted", "is_valid"
    ]

    # 动词关键词（用于关系命名）
    VERB_KEYWORDS = [
        "has", "create", "update", "delete", "belong",
        "own", "use", "contain", "manage", "assign",
        "associate", "link", "connect", "reference"
    ]

    # 名词关键词（不应出现在关系命名中）
    NOUN_KEYWORDS = [
        "parent", "child", "owner", "member", "owner",
        "group", "list", "set", "collection"
    ]

    def validate(self, ontology: Dict) -> Tuple[bool, List[Dict]]:
        """校验本体模型

        Args:
            ontology: 本体模型 JSON

        Returns:
            (is_valid, errors): 是否通过校验，以及错误列表
        """
        errors = []

        # 检查所有 12 条原则
        errors.extend(self.key_and_predicate_violations(ontology))     # P11/P04
        errors.extend(self._check_no_bidirectional_relations(ontology)) # P3
        errors.extend(self._check_field_mapping_completeness(ontology)) # P9
        errors.extend(self._check_explicit_relations(ontology))        # P7
        errors.extend(self._check_derived_relations(ontology))         # P5
        errors.extend(self._check_business_entity_priority(ontology))  # P1
        errors.extend(self._check_occams_razor(ontology))             # P2
        errors.extend(self._check_code_table_inlining(ontology))      # P6
        errors.extend(self._check_upstream_consistency(ontology))      # P8
        errors.extend(self._check_ontology_cluster_size(ontology))     # P10
        errors.extend(self._check_state_type_separation(ontology))    # P12
        errors.extend(self._check_enum_value_domain_descriptions(ontology))  # P12

        # Structural errors are independent of whether a source inventory exists.
        for cls in ontology.get("classes") or []:
            for prop in cls.get("properties", cls.get("attributes")) or []:
                if not (prop.get("name") or prop.get("attr_key") or prop.get("name_en")):
                    errors.append({"code": "attribute_name_missing", "level": "error",
                                   "message": f"类 '{cls.get('class_name', '')}' 存在未命名的属性", "details": {"class": cls.get("class_name")}})

        # 计算是否通过
        required_errors = [
            e for e in errors
            if (not e.get("principle") or e["principle"].get("required")) and e.get("level") == "error"
        ]

        is_valid = len(required_errors) == 0

        return is_valid, errors

    def key_and_predicate_violations(self, ontology: Dict) -> List[Dict]:
        """Shared structural checks for both the principle evaluator and the completion preflight."""
        return self._check_unique_class_names(ontology) + self._check_verb_naming_for_relations(ontology)

    def _check_unique_class_names(self, ontology: Dict) -> List[Dict]:
        """检查原则 11: nickname 唯一"""
        errors = []
        classes = ontology.get("classes", [])
        class_names = [cls.get("class_name") for cls in classes if cls.get("class_name")]

        duplicates = {name for name in class_names if class_names.count(name) > 1}

        for dup in duplicates:
            errors.append({
                "principle": self.PRINCIPLES[10],  # 11th principle
                "level": "error",
                "message": f"重复的类名: {dup}",
                "details": {"class_name": dup, "count": class_names.count(dup)}
            })

        return errors

    def _check_no_bidirectional_relations(self, ontology: Dict) -> List[Dict]:
        """检查原则 3：仅把缺少独立依据的反向镜像关系判为错误。"""
        from services.ontology_relationship_contract import find_bidirectional_relationship_conflicts

        errors = []
        for conflict in find_bidirectional_relationship_conflicts(
            ontology.get("relationships", [])
        ):
            errors.append({
                "principle": self.PRINCIPLES[2],
                "level": "error",
                "message": f"发现反向镜像关系：{' ↔ '.join(conflict.get('object_pair') or [])}",
                "details": conflict,
            })
        return errors

    def _check_verb_naming_for_relations(self, ontology: Dict) -> List[Dict]:
        """检查原则 4：复用真实写入合同的纯谓词规则。"""
        from services.ontology_relationship_naming import (
            RelationshipNamingContractError,
            normalize_relationship_predicate as normalize_predicate_pair,
        )
        from services.relationship_predicate_contract import (
            RelationshipPredicateContractError,
            normalize_relationship_predicate,
        )

        errors = []
        for rel in ontology.get("relationships", []):
            predicate_zh = str(rel.get("predicate_zh") or "").strip()
            predicate_en = str(rel.get("predicate_en") or "").strip()
            fallback = str(rel.get("name") or rel.get("relationship_key") or "").strip()
            endpoint_names = (
                rel.get("from_class") or rel.get("source_entity"),
                rel.get("to_class") or rel.get("target_entity"),
            )
            try:
                if predicate_zh or predicate_en:
                    normalize_predicate_pair(
                        {
                            "predicate_zh": predicate_zh,
                            "predicate_en": predicate_en,
                        },
                        endpoint_names=endpoint_names,
                    )
                elif rel.get("name") and "predicate_en" not in rel and "predicate_zh" not in rel:
                    # A legacy predicate name, never the separate technical relationship_key.
                    normalize_relationship_predicate(
                        rel["name"],
                        endpoint_names=endpoint_names,
                        field_name="predicate",
                    )
            except (RelationshipPredicateContractError, RelationshipNamingContractError) as exc:
                errors.append({
                    "principle": self.PRINCIPLES[3],
                    "level": "error",
                    "message": f"关系 '{fallback or predicate_zh or predicate_en}' 的谓词不合规：{exc}",
                    "details": {
                        "relation": fallback or predicate_zh or predicate_en,
                        "predicate_zh": predicate_zh,
                        "predicate_en": predicate_en,
                    },
                })
        return errors

    def _check_field_mapping_completeness(self, ontology: Dict, source_schemas: Optional[Dict[str, List[str]]] = None) -> List[Dict]:
        review = snapshot_disposition(ontology, source_schemas)
        findings = [{"principle": self.PRINCIPLES[8], "level": "info",
                     "message": f"源字段 {row['source_table']}.{row['source_field']} 尚未记录去向，不计入建模得分。",
                     "details": row} for row in review['missing']]
        if review['status'] == 'unknown':
            findings.append({"principle": self.PRINCIPLES[8], "level": "info", "message": "没有可核对的源字段清单，本项未评估。", "details": {}})
        return findings

    def _check_explicit_relations(self, ontology: Dict) -> List[Dict]:
        """检查原则 7: 关系显性化"""
        errors = []
        classes = ontology.get("classes", [])
        relations = ontology.get("relationships", [])

        # 构建外键映射
        fk_to_class = {}
        for cls in classes:
            class_name = cls.get("class_name")
            for prop in cls.get("properties", []):
                if prop.get("is_foreign_key"):
                    ref_table = prop.get("referenced_table", "")
                    ref_field = prop.get("referenced_field", "")
                    key = f"{ref_table}.{ref_field}"
                    fk_to_class.setdefault(key, []).append({
                        "from_class": class_name,
                        "property": prop.get("name")
                    })

        # 检查外键是否有对应的显式关系
        existing_rels = set()
        for rel in relations:
            key = (rel.get("from_class"), rel.get("to_class"))
            existing_rels.add(key)

        for fk_key, fk_info in fk_to_class.items():
            for info in fk_info:
                from_cls = info["from_class"]
                to_cls = fk_key.split(".")[0]

                if to_cls and from_cls != to_cls:
                    if (from_cls, to_cls) not in existing_rels:
                        errors.append({
                            "principle": self.PRINCIPLES[6],  # 7th principle
                            "level": "warning",
                            "message": f"外键 '{info['property']}' 缺少显式关系定义",
                            "details": {
                                "from_class": from_cls,
                                "to_class": to_cls,
                                "foreign_key": info["property"]
                            }
                        })

        for rel in relations:
            relationship_rule = rel.get("relationship_rule")
            if not requires_relationship_materialization(relationship_rule):
                # 语义关系（无规则或 materialization_type=semantic_only）
                # 有意不参与数据发布物化，不要求驱动表。
                continue
            if str(rel.get("materialization_mode") or "").strip().lower() == "semantic_only":
                continue
            if has_relationship_materialization_driver_table(relationship_rule):
                continue
            relation_name = rel.get("name") or rel.get("relationship_key") or "<unknown>"
            errors.append({
                "principle": self.PRINCIPLES[6],  # 7th principle
                "level": "warning",
                "message": f"关系 '{relation_name}' 缺少 relationship_rule.materialization_driver.table",
                "details": {
                    "relation": relation_name,
                    "missing_field": "relationship_rule.materialization_driver.table",
                }
            })

        return errors

    def _check_derived_relations(self, ontology: Dict) -> List[Dict]:
        """检查原则 5: 强语义关系 - 过滤推导关系"""
        errors = []
        relations = ontology.get("relationships", [])

        for rel in relations:
            rel_name = rel.get("name", "").lower()

            # 检查是否包含推导关系关键词
            is_derived = any(kw in rel_name for kw in self.DERIVED_RELATION_KEYWORDS)

            if is_derived:
                errors.append({
                    "principle": self.PRINCIPLES[4],  # 5th principle
                    "level": "warning",
                    "message": f"关系 '{rel.get('name')}' 可能是推导关系，建议过滤",
                    "details": {
                        "relation": rel.get("name"),
                        "reason": "包含推导关系关键词"
                    }
                })

        return errors

    def _check_business_entity_priority(self, ontology: Dict) -> List[Dict]:
        """检查原则 1: 业务实体优先 - 多表合并不超过 1 次"""
        errors = []
        classes = ontology.get("classes", [])

        # 统计每个类的来源表数量
        source_tables_count = defaultdict(set)
        for cls in classes:
            table_name = cls.get("table_name", "")
            if table_name:
                source_tables_count[cls.get("class_name", "")].add(table_name)

        # 检查是否有类来自多个表
        for class_name, tables in source_tables_count.items():
            if len(tables) > 2:  # 超过 1 次合并
                errors.append({
                    "principle": self.PRINCIPLES[0],  # 1st principle
                    "level": "warning",
                    "message": f"类 '{class_name}' 来源于多个表 ({len(tables)} 个)，可能过度合并",
                    "details": {
                        "class": class_name,
                        "source_tables": list(tables)
                    }
                })

        return errors

    def _check_occams_razor(self, ontology: Dict) -> List[Dict]:
        """检查原则 2: 奥卡姆剃刀 - 字段重叠率 < 30%"""
        errors = []
        classes = ontology.get("classes", [])
        relations = ontology.get("relationships", [])

        # 身份/键/技术性字段不参与“业务属性重叠”判断：
        # - id、*_id、*_key、平台行键（__datagov_row_key / datagovrowkey 等写法）是主外键形态；
        # - created_at/updated_at 等审计时间戳几乎每张表都有，不含“两类是否应合并”的信号。
        # 名称先归一化（去掉下划线等非字母数字）再匹配，避免平台行键大小写/下划线写法差异漏排。
        _TECH_FIELD_NAMES = {
            "id", "rowkey", "datagovrowkey",
            "createdat", "updatedat", "createtime", "updatetime", "createdtime",
            "modifiedat", "modifiedtime", "createddate", "updateddate",
            "createdate", "updatedate", "gmtcreate", "gmtmodified",
        }

        def semantic_props(cls):
            props = set()
            for prop in cls.get("properties", []):
                name = str(prop.get("name", "")).lower().strip()
                if not name:
                    continue
                normalized = re.sub(r"[^a-z0-9]", "", name)
                if normalized in _TECH_FIELD_NAMES:
                    continue
                if name.endswith("_id") or name.endswith("_key"):
                    continue
                props.add(name)
            return props

        # 检查关系两端类的属性重叠
        for rel in relations:
            from_class_name = rel.get("from_class")
            to_class_name = rel.get("to_class")

            from_cls = next((c for c in classes if c.get("class_name") == from_class_name), None)
            to_cls = next((c for c in classes if c.get("class_name") == to_class_name), None)

            if from_cls and to_cls:
                from_props = semantic_props(from_cls)
                to_props = semantic_props(to_cls)

                if from_props and to_props:
                    overlap = from_props & to_props
                    overlap_rate = len(overlap) / min(len(from_props), len(to_props))

                    if overlap_rate > 0.3:
                        errors.append({
                            "principle": self.PRINCIPLES[1],  # 2nd principle
                            "level": "warning",
                            "message": f"类 '{from_class_name}' 和 '{to_class_name}' 字段重叠率 {overlap_rate:.1%} 超过 30%",
                            "details": {
                                "overlap": list(overlap),
                                "overlap_rate": overlap_rate
                            }
                        })

        return errors

    def _check_code_table_inlining(self, ontology: Dict) -> List[Dict]:
        """检查原则 6: 属性归并 - 孤立码表内嵌"""
        errors = []
        classes = ontology.get("classes", [])

        # 找出可能是孤立码表的类
        code_tables = []
        for cls in classes:
            class_name = cls.get("class_name", "").lower()

            # 检查是否像码表
            is_code_table = any(kw in class_name for kw in ["code", "dict", "type", "category"])

            # 检查是否只有少量属性
            prop_count = len(cls.get("properties", []))
            has_id_and_name = any(p.get("name", "").lower() in ["id", "code", "name", "text"]
                                  for p in cls.get("properties", []))

            if is_code_table and prop_count <= 3 and has_id_and_name:
                code_tables.append(cls)

        # 检查孤立码表是否被内嵌
        relations = ontology.get("relationships", [])
        inlined_codes = set()

        for rel in relations:
            to_class = rel.get("to_class", "")
            for ct in code_tables:
                if to_class == ct.get("class_name"):
                    inlined_codes.add(to_class)

        # 报告未内嵌的孤立码表
        for ct in code_tables:
            if ct.get("class_name") not in inlined_codes:
                errors.append({
                    "principle": self.PRINCIPLES[5],  # 6th principle
                    "level": "info",
                    "message": f"码表 '{ct.get('class_name')}' 可考虑内嵌到主实体",
                    "details": {
                        "class": ct.get("class_name"),
                        "properties": [p.get("name") for p in ct.get("properties", [])]
                    }
                })

        return errors

    def _check_upstream_consistency(self, ontology: Dict) -> List[Dict]:
        """P08 reports traceable terminology/knowledge references for human comparison, never name similarity."""
        findings = []
        for cls in ontology.get("classes") or []:
            refs = [r for r in cls.get("evidence_refs") or [] if isinstance(r, dict) and
                    (r.get("knowledge_id") or r.get("knowledge_reference_id") or r.get("term_id") or
                     r.get("evidence_type") in {"knowledge_reference", "business_term", "industry_knowledge"})]
            findings.append({"principle": self.PRINCIPLES[7], "level": "info",
                             "message": "请结合已引用的上游术语复核业务含义。" if refs else "未记录可比对的上游术语依据，语义一致性未证实。",
                             "details": {"class": cls.get("class_name"), "knowledge_refs": refs}})
        return findings

    def _check_ontology_cluster_size(self, ontology: Dict) -> List[Dict]:
        """检查原则 10: 本体簇规模 - 每个簇包含实体数 ≥ 3"""
        errors = []
        classes = ontology.get("classes", [])
        relations = ontology.get("relationships", [])

        if not classes:
            return errors

        # 构建邻接表
        adjacency = defaultdict(set)
        for rel in relations:
            adjacency[rel.get("from_class", "")].add(rel.get("to_class", ""))
            adjacency[rel.get("to_class", "")].add(rel.get("from_class", ""))

        # 找出所有连通分量
        visited = set()
        clusters = []

        for cls in classes:
            class_name = cls.get("class_name", "")
            if class_name not in visited:
                cluster = self._dfs_cluster(class_name, adjacency, visited)
                clusters.append(cluster)

        # 检查每个簇的规模
        for cluster in clusters:
            if len(cluster) < 3 and len(cluster) > 1:
                errors.append({
                    "principle": self.PRINCIPLES[9],  # 10th principle
                    "level": "info",
                    "message": f"本体簇包含 {len(cluster)} 个实体，建议 ≥ 3 个以保持语义完整性",
                    "details": {
                        "classes": list(cluster),
                        "cluster_size": len(cluster)
                    }
                })

        return errors

    def _check_state_type_separation(self, ontology: Dict) -> List[Dict]:
        """检查原则 12: 状态与类型分离 - 状态不作为子类"""
        errors = []
        classes = ontology.get("classes", [])

        for cls in classes:
            class_name = cls.get("class_name", "").lower()

            # 检查类名是否包含状态关键词
            is_state_class = any(kw in class_name for kw in self.STATUS_KEYWORDS)

            if is_state_class:
                # 属性少的才可能是“状态值类”（应合并为属性/枚举）；
                # 属性丰富的（如 status_history 状态历史）是真实实体/事实对象，不应误报
                prop_count = len(cls.get("properties", []))
                if prop_count <= 5:
                    errors.append({
                        "principle": self.PRINCIPLES[11],  # 12th principle
                        "level": "warning",
                        "message": f"类 '{cls.get('class_name')}' 属性较少，可能是状态类而非实体类，建议合并为属性或枚举",
                        "details": {
                            "class": cls.get("class_name"),
                            "properties": [p.get("name") for p in cls.get("properties", [])]
                        }
                    })

        return errors

    def _check_enum_value_domain_descriptions(self, ontology: Dict) -> List[Dict]:
        """检查有值域证据的枚举属性是否保留了用户可读说明。"""
        errors = []
        for cls in ontology.get("classes", []):
            for prop in cls.get("properties", cls.get("attributes", [])):
                evidence = detect_enum_value_evidence(
                    attribute_names=[
                        prop.get("name"),
                        prop.get("attr_key"),
                        prop.get("name_en"),
                        prop.get("alias"),
                        prop.get("name_zh"),
                    ],
                    data_type=prop.get("type") or prop.get("data_type"),
                    column=prop,
                )
                problem = validate_enum_description(prop.get("description"), evidence)
                if not problem:
                    continue
                prop_name = (
                    prop.get("alias")
                    or prop.get("name_zh")
                    or prop.get("name")
                    or prop.get("attr_key")
                )
                errors.append({
                    "principle": self.PRINCIPLES[11],
                    "level": "warning",
                    "message": f"属性 '{prop_name}' 缺少与证据一致的枚举值域说明",
                    "details": {
                        "code": "enum_value_domain_description_incomplete",
                        "class": cls.get("class_name"),
                        "property": prop.get("name") or prop.get("attr_key"),
                        "evidence_scope": evidence.get("scope"),
                        "values": evidence.get("values"),
                        "problem": problem,
                    },
                })
        return errors

    def _dfs_cluster(self, node: str, adjacency: Dict, visited: Set[str]) -> Set[str]:
        """DFS 遍历找连通分量"""
        visited.add(node)
        cluster = {node}

        for neighbor in adjacency.get(node, []):
            if neighbor not in visited:
                cluster |= self._dfs_cluster(neighbor, adjacency, visited)

        return cluster

    def _to_snake_case(self, text: str) -> str:
        """转换为 snake_case"""
        import re
        text = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', text)
        text = re.sub('([a-z0-9])([A-Z])', r'\1_\2', text)
        return text.lower()

    def get_validation_report(self, ontology: Dict) -> Dict:
        """生成统一原则报告，明确区分阻断失败、建议复核和未评估。

        只有 `scored=True` 的原则允许因 error 级 finding 判失败。warning/info
        始终是可追溯诊断，不能把原则变成“未通过”。
        """
        is_valid, errors = self.validate(ontology)

        errors_by_principle = defaultdict(list)
        for error in errors:
            principle_id = (error.get("principle") or {}).get("id", 0)
            if principle_id:
                errors_by_principle[principle_id].append(error)

        scored = [p for p in self.PRINCIPLES if p.get("scored", True)]
        principle_results = []
        for definition in self.PRINCIPLES:
            principle_id = int(definition["id"])
            findings = list(errors_by_principle.get(principle_id, []))
            blocking_findings = [
                item for item in findings
                if definition.get("scored", True)
                and str(item.get("level") or "info").lower() == "error"
            ]
            advisory_findings = [
                item for item in findings
                if item not in blocking_findings
            ]
            scored_principle = bool(definition.get("scored", True))
            if not scored_principle:
                status = "not_evaluated"
                passed = None
            elif blocking_findings:
                status = "fail"
                passed = False
            else:
                status = "pass"
                passed = True
            principle_results.append({
                "id": principle_id,
                "code": f"P{principle_id:02d}",
                "principle": definition["name"],
                "name": definition["name"],
                "description": definition.get("description") or "",
                "required": bool(definition.get("required")),
                "scored": scored_principle,
                "passed": passed,
                "status": status,
                "needs_review": bool(advisory_findings),
                "evidence_level": "structural_contract" if scored_principle else "advisory",
                "findings": findings,
                "blocking_findings": blocking_findings,
                "advisory_findings": advisory_findings,
                "evidence": [item.get("details") or {} for item in findings],
                "detail": "；".join(
                    str(item.get("message") or "").strip()
                    for item in findings
                    if str(item.get("message") or "").strip()
                ) or (
                    "本项仅作治理提示，不参与自动通过/失败判定。"
                    if not scored_principle else ("当前对象技术键未发现重复；跨版本稳定性未验证。" if principle_id == 11 else "当前检查已通过。")
                ),
                "suggestion": "；".join(
                    str(item.get("message") or "").strip()
                    for item in findings
                    if str(item.get("message") or "").strip()
                ),
            })

        failed_ids = [item["id"] for item in principle_results if item["status"] == "fail"]
        passed_ids = [item["id"] for item in principle_results if item["status"] == "pass"]
        advisory_ids = [item["id"] for item in principle_results if item["needs_review"]]
        scored_count = len(scored)
        score = round(len(passed_ids) / scored_count * 100) if scored_count else 100

        if score >= 90:
            quality_level = "excellent"
        elif score >= 80:
            quality_level = "good"
        elif score >= 70:
            quality_level = "acceptable"
        else:
            quality_level = "poor"

        errors_by_level = defaultdict(list)
        for error in errors:
            errors_by_level[error.get("level", "info")].append(error)

        return {
            "is_valid": is_valid,
            "structural_errors": [e for e in errors if not e.get("principle") and e.get("level") == "error"],
            "score": score,
            "quality_level": quality_level,
            "total_principles": len(self.PRINCIPLES),
            "scored_principles": scored_count,
            "passed_principles": len(passed_ids),
            "failed_principles": len(failed_ids),
            "errors_by_level": {
                "error": len(errors_by_level.get("error", [])),
                "warning": len(errors_by_level.get("warning", [])),
                "info": len(errors_by_level.get("info", [])),
            },
            "passed_principle_ids": passed_ids,
            "failed_principle_ids": failed_ids,
            "advisory_principle_ids": advisory_ids,
            "principle_results": principle_results,
            # V2.0 governance observations are advisory only and never change
            # is_valid/score above; callers can read this optional report block.
            "governance_v2": review_ontology_governance(ontology),
            "errors": errors,
            "principles": self.PRINCIPLES,
        }

    def get_principle_by_id(self, principle_id: int) -> Dict:
        """根据 ID 获取原则定义"""
        for p in self.PRINCIPLES:
            if p["id"] == principle_id:
                return p
        return {}


# 全局实例
ontology_checker = OntologyChecker()
