"""兼容旧 import 路径的统一映射服务入口。"""

from app.services.ontology_mapping_service import OntologyMappingService, ontology_mapping_service

__all__ = ["OntologyMappingService", "ontology_mapping_service"]
