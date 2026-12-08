"""规则注册表"""
import asyncio
import json
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime
from app.log_config import get_logger
from services.rules.engine import Rule, RuleType, RuleStatus, normalize_rule_type_value
from services.rules.dsl import rule_dsl
from services.memory.persistent_store import MemoryDimension

logger = get_logger(__name__)


class RuleRegistry:
    """规则注册表

    负责：
    1. 从文件/数据库加载规则
    2. 规则的持久化
    3. 规则版本管理
    4. 规则导入/导出
    """

    def __init__(self):
        self._rules: Dict[str, Rule] = {}
        self._lock = asyncio.Lock()
        self._loaded = False
        logger.info("RuleRegistry initialized")

    async def load_rules(self, rules_dir: Optional[Path] = None):
        """加载规则

        Args:
            rules_dir: 规则文件目录
        """
        if rules_dir is None:
            project_root = Path(__file__).parent.parent.parent
            rules_dir = project_root / "rules"

        if not rules_dir.exists():
            logger.warning(f"Rules directory not found: {rules_dir}")
            return

        async with self._lock:
            for rule_file in rules_dir.glob("**/*.json"):
                try:
                    await self._load_rule_file(rule_file)
                except Exception as e:
                    logger.error(f"Failed to load rule file {rule_file}: {e}")

        self._loaded = True
        logger.info(f"Loaded {len(self._rules)} rules")

    async def _load_rule_file(self, rule_file: Path):
        """加载单个规则文件"""
        with open(rule_file, "r", encoding="utf-8") as f:
            rule_data = json.load(f)

        if isinstance(rule_data, dict) and "rule_id" in rule_data:
            # 单个规则
            rule = self._parse_rule(rule_data)
            self._rules[rule.rule_id] = rule
        elif isinstance(rule_data, list):
            # 规则列表
            for item in rule_data:
                rule = self._parse_rule(item)
                self._rules[rule.rule_id] = rule

    def _parse_rule(self, data: Dict) -> Rule:
        """解析规则数据"""
        rule_type = normalize_rule_type_value(data.get("rule_type", "soft"), default=RuleType.SOFT)
        dimension = MemoryDimension(data.get("dimension", "project"))

        return Rule(
            rule_id=data.get("rule_id", ""),
            rule_type=rule_type,
            name=data.get("name", ""),
            description=data.get("description", ""),
            condition=data.get("condition", ""),
            condition_schema=data.get("condition_schema", {}),
            action=data.get("action", ""),
            action_params=data.get("action_params", {}),
            action_schema=data.get("action_schema", {}),
            dimension=dimension,
            priority=data.get("priority", 0),
            tags=data.get("tags", []),
            version=data.get("version", "1.0.0"),
            is_active=data.get("is_active", True),
            status=RuleStatus(data.get("status", "active")),
        )

    async def save_rules(self, rules_dir: Optional[Path] = None):
        """保存规则到文件"""
        if rules_dir is None:
            project_root = Path(__file__).parent.parent.parent
            rules_dir = project_root / "rules"

        rules_dir.mkdir(parents=True, exist_ok=True)

        async with self._lock:
            # 按维度分组保存
            by_dimension = {}
            for rule in self._rules.values():
                dim_key = rule.dimension.value
                if dim_key not in by_dimension:
                    by_dimension[dim_key] = []
                by_dimension[dim_key].append(self._rule_to_dict(rule))

            # 保存到文件
            for dim, rules in by_dimension.items():
                file_path = rules_dir / f"{dim}_rules.json"
                with open(file_path, "w", encoding="utf-8") as f:
                    json.dump(rules, f, ensure_ascii=False, indent=2)

        logger.info(f"Saved {len(self._rules)} rules to {rules_dir}")

    def _rule_to_dict(self, rule: Rule) -> Dict:
        """将规则转换为字典"""
        return {
            "rule_id": rule.rule_id,
            "rule_type": rule.rule_type.value,
            "name": rule.name,
            "description": rule.description,
            "condition": rule.condition,
            "condition_schema": rule.condition_schema,
            "action": rule.action,
            "action_params": rule.action_params,
            "action_schema": rule.action_schema,
            "dimension": rule.dimension.value,
            "priority": rule.priority,
            "tags": rule.tags,
            "version": rule.version,
            "is_active": rule.is_active,
            "status": rule.status.value,
        }

    async def register_rule(self, rule: Rule) -> str:
        """注册规则"""
        async with self._lock:
            self._rules[rule.rule_id] = rule
        logger.info(f"Registered rule: {rule.rule_id}")
        return rule.rule_id

    async def unregister_rule(self, rule_id: str) -> bool:
        """注销规则"""
        async with self._lock:
            if rule_id in self._rules:
                del self._rules[rule_id]
                logger.info(f"Unregistered rule: {rule_id}")
                return True
        return False

    def get_rule(self, rule_id: str) -> Optional[Rule]:
        """获取规则"""
        return self._rules.get(rule_id)

    def get_rules(
        self,
        rule_type: Optional[RuleType] = None,
        dimension: Optional[MemoryDimension] = None,
        active_only: bool = True
    ) -> List[Rule]:
        """获取规则列表"""
        rules = list(self._rules.values())

        if rule_type:
            rules = [r for r in rules if r.rule_type == rule_type]

        if dimension:
            rules = [r for r in rules if r.dimension == dimension]

        if active_only:
            rules = [r for r in rules if r.is_active and r.status == RuleStatus.ACTIVE]

        rules.sort(key=lambda r: r.priority, reverse=True)
        return rules

    async def create_rule_from_dsl(
        self,
        name: str,
        condition: str,
        action: str,
        rule_type: RuleType = RuleType.SOFT,
        dimension: MemoryDimension = MemoryDimension.PROJECT,
        action_params: Optional[Dict] = None,
        priority: int = 0,
        tags: Optional[List[str]] = None
    ) -> Rule:
        """从 DSL 创建规则

        Args:
            name: 规则名称
            condition: DSL 条件表达式
            action: 动作名称
            rule_type: 规则类型
            dimension: 记忆维度
            action_params: 动作参数
            priority: 优先级
            tags: 标签

        Returns:
            创建的规则
        """
        import uuid

        rule = Rule(
            rule_id=str(uuid.uuid4()),
            rule_type=rule_type,
            name=name,
            description="",
            condition=condition,
            condition_schema={},
            action=action,
            action_params=action_params or {},
            action_schema={},
            dimension=dimension,
            priority=priority,
            tags=tags or [],
        )

        await self.register_rule(rule)
        return rule

    def export_rules(
        self,
        rule_ids: Optional[List[str]] = None,
        format: str = "json"
    ) -> str:
        """导出规则"""
        if rule_ids:
            rules = [self._rules[rid] for rid in rule_ids if rid in self._rules]
        else:
            rules = list(self._rules.values())

        rules_data = [self._rule_to_dict(r) for r in rules]

        if format == "json":
            return json.dumps(rules_data, ensure_ascii=False, indent=2)
        elif format == "yaml":
            import yaml
            return yaml.dump(rules_data, allow_unicode=True, default_flow_style=False)

        return str(rules_data)

    async def import_rules(
        self,
        rules_data: str,
        format: str = "json",
        replace: bool = False
    ) -> int:
        """导入规则

        Args:
            rules_data: 规则数据 (JSON 或 YAML)
            format: 数据格式
            replace: 是否替换现有规则

        Returns:
            导入的规则数量
        """
        if format == "json":
            rules_list = json.loads(rules_data)
        elif format == "yaml":
            import yaml
            rules_list = yaml.safe_load(rules_data)
        else:
            raise ValueError(f"Unsupported format: {format}")

        imported_count = 0
        async with self._lock:
            for rule_data in rules_list:
                rule = self._parse_rule(rule_data)

                if rule.rule_id in self._rules:
                    if replace:
                        self._rules[rule.rule_id] = rule
                        imported_count += 1
                    else:
                        # 跳过已存在的规则
                        continue
                else:
                    self._rules[rule.rule_id] = rule
                    imported_count += 1

        logger.info(f"Imported {imported_count} rules")
        return imported_count


# 全局实例
rule_registry = RuleRegistry()
