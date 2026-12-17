"""管理员确认的关系专属来源表声明。"""
from sqlalchemy import Column, ForeignKey, Integer, JSON, UniqueConstraint

from app.database import Base


class RelationshipBridgeDeclaration(Base):
    __tablename__ = 'relationship_bridge_declarations'

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    ontology_id = Column(Integer, ForeignKey('ontology_models.id', ondelete='CASCADE'), nullable=False)
    relationship_id = Column(Integer, ForeignKey('ontology_relationships.id', ondelete='CASCADE'), nullable=False)
    confirmed_by = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    declaration = Column(JSON, nullable=False)

    __table_args__ = (UniqueConstraint('relationship_id', name='uq_relationship_bridge_declaration_relation'),)
