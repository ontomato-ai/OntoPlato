"""本体有向图路径验证服务（OAG 确定性层）。

把本体对象当作节点、关系当作有向边，提供确定性的路径闭包、方向校验、
连通性校验和属性归属校验。业务问题可回答性判断必须基于本服务的确定性结果；
LLM 只负责业务问题语义解析、概念到对象/关系/属性的映射，以及多个候选
路径之间的语义选择与解释。

同一本体、同一输入，本服务永远产出同一路径集合——这是消除「同一数据源
不同本体 / 不同轮次结果漂移」的关键。

边的方向语义：
- 权威物理方向始终是 source_entity_id -> target_entity_id。
- direction == "bidirectional" 的边允许两端遍历；
- 其余（forward / backward）按 source -> target 单向遍历（direction 仅是
  谓词语义标记，不改变物理方向）。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class GraphEntity:
    """图节点：一个本体对象。"""
    key: str  # 规范 entity_key
    aliases: frozenset[str] = frozenset()  # casefold 的 entity_key + name_en + name_zh


@dataclass(frozen=True)
class GraphEdge:
    """有向边：一条本体关系（source -> target）。"""
    key: str  # relationship_key
    predicate_zh: str
    predicate_en: str
    source: str  # 源实体规范 key
    target: str  # 目标实体规范 key
    materialization_mode: str = "source_backed"
    direction: str = "forward"  # forward / backward / bidirectional

    @property
    def is_bidirectional(self) -> bool:
        return self.direction.casefold() == "bidirectional"


@dataclass(frozen=True)
class DirectedPath:
    """一条确定性的有向支撑路径。"""
    nodes: tuple[str, ...]  # 有序实体规范 key
    edges: tuple[GraphEdge, ...]  # 有序有向边，与 nodes 长度差 1
    length: int  # 跳数

    def to_payload(self) -> dict[str, Any]:
        return {
            "nodes": list(self.nodes),
            "edges": [
                {
                    "source": edge.source,
                    "target": edge.target,
                    "relationship_key": edge.key,
                    "predicate_zh": edge.predicate_zh,
                    "predicate_en": edge.predicate_en,
                    "materialization_mode": edge.materialization_mode,
                    "direction": edge.direction,
                }
                for edge in self.edges
            ],
            "length": self.length,
        }


@dataclass
class PathVerificationResult:
    """evidence_path 的确定性校验结果。"""
    is_connected: bool = True
    is_directed: bool = True
    is_acyclic: bool = True
    relationships: list[str] = field(default_factory=list)
    entity_nodes: list[str] = field(default_factory=list)
    components: list[list[str]] = field(default_factory=list)
    direction_errors: list[str] = field(default_factory=list)
    orphan_relationships: list[str] = field(default_factory=list)
    missing_endpoint_entities: list[str] = field(default_factory=list)
    attribute_errors: list[str] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        return {
            "is_connected": self.is_connected,
            "is_directed": self.is_directed,
            "is_acyclic": self.is_acyclic,
            "relationships": self.relationships,
            "entity_nodes": self.entity_nodes,
            "components": self.components,
            "direction_errors": self.direction_errors,
            "orphan_relationships": self.orphan_relationships,
            "missing_endpoint_entities": self.missing_endpoint_entities,
            "attribute_errors": self.attribute_errors,
        }


class OntologyDirectedGraph:
    """本体有向图 + 路径闭包 + evidence_path 校验。"""

    def __init__(self) -> None:
        self._entities: dict[str, GraphEntity] = {}
        self._alias_to_key: dict[str, str] = {}
        self._edges: list[GraphEdge] = []
        self._outgoing: dict[str, list[GraphEdge]] = {}
        self._incoming: dict[str, list[GraphEdge]] = {}
        # 属性归属：entity_key -> {attr casefold 别名}
        self._entity_attributes: dict[str, set[str]] = {}

    # ── 构建 ──────────────────────────────────────────────────────────────
    def add_entity(self, key: str, aliases: Iterable[str] = ()) -> None:
        canonical = str(key or "").strip()
        if not canonical:
            return
        alias_set = {canonical.casefold()}
        for alias in aliases:
            text = str(alias or "").strip()
            if text:
                alias_set.add(text.casefold())
        self._entities[canonical] = GraphEntity(key=canonical, aliases=frozenset(alias_set))
        for alias in alias_set:
            self._alias_to_key[alias] = canonical

    def add_attribute(self, entity: str, attr: str, aliases: Iterable[str] = ()) -> None:
        """登记属性归属：attr 属于 entity。"""
        entity_key = self.resolve_entity(entity)
        if not entity_key:
            return
        alias_set: set[str] = set()
        for value in (attr, *aliases):
            text = str(value or "").strip()
            if text:
                alias_set.add(text.casefold())
        self._entity_attributes.setdefault(entity_key, set()).update(alias_set)

    def add_relationship(
        self,
        *,
        key: str,
        source: str,
        target: str,
        predicate_zh: str = "",
        predicate_en: str = "",
        materialization_mode: str = "source_backed",
        direction: str = "forward",
    ) -> None:
        source_key = self.resolve_entity(source)
        target_key = self.resolve_entity(target)
        if not source_key or not target_key or not key:
            return
        edge = GraphEdge(
            key=str(key).strip(),
            predicate_zh=str(predicate_zh or "").strip(),
            predicate_en=str(predicate_en or "").strip(),
            source=source_key,
            target=target_key,
            materialization_mode=str(materialization_mode or "source_backed").strip(),
            direction=str(direction or "forward").strip(),
        )
        self._edges.append(edge)
        self._outgoing.setdefault(source_key, []).append(edge)
        self._incoming.setdefault(target_key, []).append(edge)

    # ── 查询 ──────────────────────────────────────────────────────────────
    @property
    def entity_keys(self) -> set[str]:
        return set(self._entities)

    @property
    def edge_count(self) -> int:
        return len(self._edges)

    @property
    def attribute_owners(self) -> dict[str, set[str]]:
        return {key: set(values) for key, values in self._entity_attributes.items()}

    def resolve_entity(self, value: Any) -> str | None:
        """把任意别名（entity_key/name_en/name_zh，忽略大小写）解析成规范 key。"""
        text = str(value or "").strip()
        if not text:
            return None
        return self._alias_to_key.get(text.casefold())

    def edge_by_relation(self, relation: str) -> GraphEdge | None:
        """按 relationship_key 定位边（casefold）。"""
        target = str(relation or "").strip().casefold()
        if not target:
            return None
        for edge in self._edges:
            if edge.key.casefold() == target:
                return edge
        return None

    def edge_between(self, source: str, target: str) -> GraphEdge | None:
        """返回 source -> target 方向的第一条边。"""
        source_key = self.resolve_entity(source)
        target_key = self.resolve_entity(target)
        if not source_key or not target_key:
            return None
        for edge in self._outgoing.get(source_key, []):
            if edge.target == target_key:
                return edge
        return None

    def _adjacent(self, node: str) -> list[tuple[str, GraphEdge]]:
        """返回从 node 出发可达的 (neighbor, edge) 列表。

        forward/backward 边只允许 source -> target；bidirectional 边两端皆可。
        """
        result: list[tuple[str, GraphEdge]] = []
        for edge in self._outgoing.get(node, []):
            result.append((edge.target, edge))
        for edge in self._incoming.get(node, []):
            if edge.is_bidirectional:
                result.append((edge.source, edge))
        return result

    # ── 路径闭包 ──────────────────────────────────────────────────────────
    def find_paths(
        self,
        source: str,
        target: str,
        *,
        max_depth: int = 4,
        max_paths: int = 20,
    ) -> list[DirectedPath]:
        """从 source 到 target 的所有有向路径（BFS，带环检测与深度限制）。

        返回按跳数升序、按路径稳定排序的确定性结果。
        """
        source_key = self.resolve_entity(source)
        target_key = self.resolve_entity(target)
        if not source_key or not target_key or source_key == target_key:
            return []
        if max_depth < 1:
            return []

        paths: list[DirectedPath] = []
        queue: deque[tuple[str, tuple[str, ...], tuple[GraphEdge, ...]]] = deque()
        queue.append((source_key, (source_key,), ()))
        while queue and len(paths) < max_paths:
            current, visited_nodes, visited_edges = queue.popleft()
            if len(visited_edges) >= max_depth:
                continue
            for next_node, edge in self._adjacent(current):
                if next_node in visited_nodes:
                    continue
                new_nodes = visited_nodes + (next_node,)
                new_edges = visited_edges + (edge,)
                if next_node == target_key:
                    paths.append(
                        DirectedPath(
                            nodes=new_nodes,
                            edges=new_edges,
                            length=len(new_edges),
                        )
                    )
                else:
                    queue.append((next_node, new_nodes, new_edges))
        # 确定性排序：跳数 -> 节点序列 -> 边 key 序列。
        paths.sort(key=lambda p: (p.length, p.nodes, tuple(e.key for e in p.edges)))
        return paths

    def reachable_from(self, source: str, *, max_depth: int = 4) -> set[str]:
        """返回从 source 出发可达的实体集合（含 source）。"""
        source_key = self.resolve_entity(source)
        if not source_key:
            return set()
        visited: set[str] = {source_key}
        queue: deque[tuple[str, int]] = deque([(source_key, 0)])
        while queue:
            current, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for next_node, _edge in self._adjacent(current):
                if next_node not in visited:
                    visited.add(next_node)
                    queue.append((next_node, depth + 1))
        return visited

    def weak_components(self) -> list[list[str]]:
        """无向连通分量（把关系边当作无向边），返回每分量的实体规范 key 列表。"""
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            parent.setdefault(a, a)
            parent.setdefault(b, b)
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for entity_key in self._entities:
            parent.setdefault(entity_key, entity_key)
        for edge in self._edges:
            union(edge.source, edge.target)

        buckets: dict[str, list[str]] = {}
        for entity_key in self._entities:
            buckets.setdefault(find(entity_key), []).append(entity_key)
        return [sorted(nodes) for nodes in buckets.values()]

    # ── 属性归属 ──────────────────────────────────────────────────────────
    def entity_has_attribute(self, entity: str, attribute: str) -> bool:
        """判断 attribute 是否归属于 entity（都支持别名解析）。"""
        entity_key = self.resolve_entity(entity)
        if not entity_key:
            return False
        attr_text = str(attribute or "").strip().casefold()
        if not attr_text:
            return False
        return attr_text in self._entity_attributes.get(entity_key, set())

    def attribute_owner(self, attribute: str) -> list[str]:
        """返回拥有该属性的实体规范 key 列表（属性名可能跨实体重复）。"""
        attr_text = str(attribute or "").strip().casefold()
        if not attr_text:
            return []
        owners = [
            entity_key
            for entity_key, attrs in self._entity_attributes.items()
            if attr_text in attrs
        ]
        return sorted(owners)

    # ── evidence_path 校验 ────────────────────────────────────────────────
    def verify_evidence_path(
        self,
        evidence_path: Iterable[Mapping[str, Any]],
    ) -> PathVerificationResult:
        """校验 evidence_path 是否构成连通、方向正确、属性归属正确的本体事实链。

        evidence_path 是扁平列表（object / attribute / relationship 节点）。这里：
        1. 提取所有 relationship 节点，回读它们的 source/target；
        2. 以关系为边、实体为顶点，检查是否构成连通子图（无孤立关系）；
        3. 检查有向子图是否存在环（方向冲突）；
        4. 校验 attribute 节点是否归属于声明的实体。

        返回确定性校验结果，供上层拒绝不连通的依据或提示补桥接关系。
        """
        result = PathVerificationResult()

        for evidence in evidence_path:
            if not isinstance(evidence, Mapping):
                continue
            kind = str(evidence.get("type") or "").strip().lower()
            entity = self.resolve_entity(evidence.get("entity"))

            if kind == "object":
                if entity:
                    if entity not in result.entity_nodes:
                        result.entity_nodes.append(entity)
                else:
                    result.missing_endpoint_entities.append(str(evidence.get("entity") or "").strip())
                continue

            if kind == "attribute":
                entity_text = str(evidence.get("entity") or "").strip()
                attribute_text = str(evidence.get("attribute") or "").strip()
                if entity and entity not in result.entity_nodes:
                    result.entity_nodes.append(entity)
                if not attribute_text:
                    result.attribute_errors.append(f"属性节点缺少 attribute 字段：{evidence!r}")
                    continue
                if not self.entity_has_attribute(entity_text, attribute_text):
                    result.attribute_errors.append(
                        f"属性 {attribute_text} 不属于实体 {entity_text or '(未声明实体)'}"
                    )
                continue

            if kind == "relationship":
                relation = str(evidence.get("relation") or "").strip()
                if not relation:
                    continue
                edge = self.edge_by_relation(relation)
                if edge is None:
                    result.missing_endpoint_entities.append(relation)
                    result.is_connected = False
                    continue
                if relation not in result.relationships:
                    result.relationships.append(relation)
                for node in (edge.source, edge.target):
                    if node not in result.entity_nodes:
                        result.entity_nodes.append(node)
                continue

        if not result.relationships:
            # 无关系依据时不判定连通失败：单实体/单属性问题无需关系链。
            return result

        rel_edges: list[tuple[str, str, str]] = []
        for relation in result.relationships:
            edge = self.edge_by_relation(relation)
            if edge is not None:
                rel_edges.append((edge.key, edge.source, edge.target))

        # 1) 连通分量（无向）。
        components = self._connected_components(rel_edges)
        result.components = components
        if len(components) > 1:
            result.is_connected = False
            # 最大分量中的实体集合用于识别孤立关系。
            largest = max(components, key=len)
            largest_set = set(largest)
            result.orphan_relationships = [
                key
                for key, _src, _tgt in rel_edges
                if _src not in largest_set or _tgt not in largest_set
            ]

        # 2) 有向环检测。
        result.is_acyclic = self._is_acyclic(rel_edges)
        if not result.is_acyclic:
            result.is_directed = False
            result.direction_errors.append("evidence_path 关系链存在有向环，方向冲突。")

        return result

    @staticmethod
    def _connected_components(
        rel_edges: list[tuple[str, str, str]],
    ) -> list[list[str]]:
        """无向连通分量（把关系当作实体之间的无向边），返回每分量的实体 key。"""
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            parent.setdefault(a, a)
            parent.setdefault(b, b)
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for _key, source, target in rel_edges:
            union(source, target)

        buckets: dict[str, list[str]] = {}
        for _key, source, target in rel_edges:
            root = find(source)
            bucket = buckets.setdefault(root, [])
            for node in (source, target):
                if node not in bucket:
                    bucket.append(node)
        return [sorted(nodes) for nodes in buckets.values()]

    @staticmethod
    def _is_acyclic(rel_edges: list[tuple[str, str, str]]) -> bool:
        """判断有向关系子图是否无环（Kahn 拓扑排序）。"""
        nodes: set[str] = set()
        outgoing: dict[str, list[str]] = {}
        indegree: dict[str, int] = {}
        for key, source, target in rel_edges:
            nodes.add(source)
            nodes.add(target)
            outgoing.setdefault(source, []).append(target)
            indegree.setdefault(source, 0)
            indegree[target] = indegree.get(target, 0) + 1

        queue = deque(sorted(node for node in nodes if indegree.get(node, 0) == 0))
        visited = 0
        while queue:
            node = queue.popleft()
            visited += 1
            for neighbor in outgoing.get(node, []):
                indegree[neighbor] -= 1
                if indegree[neighbor] == 0:
                    queue.append(neighbor)
        return visited == len(nodes)


def build_directed_graph(
    entities: Iterable[Mapping[str, Any]],
    attributes: Iterable[Mapping[str, Any]] = (),
    relationships: Iterable[Mapping[str, Any]] = (),
) -> OntologyDirectedGraph:
    """从结构化本体对象/属性/关系构建有向图。

    entities:      [{entity_key, name_en, name_zh}, ...]
    attributes:    [{entity_key, attr_key, name_en, name_zh}, ...]
    relationships: [{relationship_key, source_entity_key, target_entity_key,
                     predicate_zh, predicate_en, materialization_mode, direction}, ...]
    """
    graph = OntologyDirectedGraph()
    for entity in entities:
        key = str(
            entity.get("entity_key") or entity.get("key") or entity.get("name_en") or ""
        ).strip()
        if not key:
            continue
        graph.add_entity(
            key,
            aliases=(entity.get("name_en"), entity.get("name_zh"), entity.get("name")),
        )

    for attribute in attributes:
        entity_key = str(
            attribute.get("entity_key")
            or attribute.get("entity")
            or attribute.get("owner_entity_key")
            or ""
        ).strip()
        attr_key = str(
            attribute.get("attr_key")
            or attribute.get("key")
            or attribute.get("name_en")
            or ""
        ).strip()
        if not entity_key or not attr_key:
            continue
        graph.add_attribute(
            entity_key,
            attr_key,
            aliases=(attribute.get("name_en"), attribute.get("name_zh"), attribute.get("name")),
        )

    for relationship in relationships:
        source = relationship.get("source_entity_key") or relationship.get("source")
        target = relationship.get("target_entity_key") or relationship.get("target")
        graph.add_relationship(
            key=str(
                relationship.get("relationship_key") or relationship.get("key") or ""
            ).strip(),
            source=str(source or "").strip(),
            target=str(target or "").strip(),
            predicate_zh=str(relationship.get("predicate_zh") or "").strip(),
            predicate_en=str(relationship.get("predicate_en") or "").strip(),
            materialization_mode=str(
                relationship.get("materialization_mode") or "source_backed"
            ).strip(),
            direction=str(relationship.get("direction") or "forward").strip(),
        )
    return graph
