"""支持中心领域模型。"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class SupportIssue(Base):
    """支持问题单。"""

    __tablename__ = "support_issues"

    id = Column(Integer, primary_key=True, autoincrement=True)
    issue_id = Column(String(50), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    conversation_id = Column(String(50), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="open", index=True)
    priority = Column(String(20), nullable=False, default="medium")
    category = Column(String(50), nullable=False, default="general", index=True)
    source = Column(String(50), nullable=False, default="ai_support")
    reporter_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    assignee_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    related_entity_type = Column(String(100), nullable=True)
    related_entity_id = Column(String(100), nullable=True)
    context_payload = Column(JSON, nullable=False, default=dict)
    resolution_summary = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    project = relationship("Project")
    reporter = relationship("User", foreign_keys=[reporter_user_id])
    assignee = relationship("User", foreign_keys=[assignee_user_id])
    events = relationship("SupportIssueEvent", back_populates="issue", cascade="all, delete-orphan")
    feedbacks = relationship("SupportFeedback", back_populates="issue")


class SupportIssueEvent(Base):
    """问题单事件流。"""

    __tablename__ = "support_issue_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(50), unique=True, nullable=False, index=True)
    issue_pk_id = Column(Integer, ForeignKey("support_issues.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(50), nullable=False, default="note")
    content = Column(Text, nullable=False)
    payload_json = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    issue = relationship("SupportIssue", back_populates="events")
    creator = relationship("User")


class SupportFeedback(Base):
    """支持反馈。"""

    __tablename__ = "support_feedbacks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    feedback_id = Column(String(50), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    conversation_id = Column(String(50), nullable=True, index=True)
    issue_pk_id = Column(Integer, ForeignKey("support_issues.id", ondelete="SET NULL"), nullable=True, index=True)
    feedback_type = Column(String(50), nullable=False, default="answer_quality")
    rating = Column(Integer, nullable=True)
    status = Column(String(50), nullable=False, default="open", index=True)
    content = Column(Text, nullable=False)
    context_payload = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    project = relationship("Project")
    issue = relationship("SupportIssue", back_populates="feedbacks")
    creator = relationship("User")


class SupportKnowledgeSource(Base):
    """支持知识源。"""

    __tablename__ = "support_knowledge_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    knowledge_source_id = Column(String(50), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    conversation_id = Column(String(50), nullable=True, index=True)
    name = Column(String(255), nullable=False)
    source_type = Column(String(50), nullable=False, default="external_docs", index=True)
    ingest_method = Column(String(50), nullable=False, default="manual")
    visibility = Column(String(20), nullable=False, default="project")
    source_uri = Column(String(1000), nullable=True)
    object_key = Column(String(1000), nullable=True)
    file_name = Column(String(255), nullable=True)
    mime_type = Column(String(120), nullable=True)
    status = Column(String(50), nullable=False, default="ready", index=True)
    summary = Column(Text, nullable=True)
    tags = Column(JSON, nullable=False, default=list)
    chunk_count = Column(Integer, nullable=False, default=0)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    last_indexed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    project = relationship("Project")
    creator = relationship("User")
