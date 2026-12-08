"""Password recovery persistence models."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String

from app.database import Base
from app.time_utils import utc_now


class PasswordResetToken(Base):
    """Short-lived, single-use password reset credential stored as a hash."""

    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_password_reset_user_created", "user_id", "created_at"),
        Index("idx_password_reset_expires", "expires_at"),
    )

