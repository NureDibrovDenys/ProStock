from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, DateTime, Enum, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.enums import AuditEventType, AuditEntityType

if TYPE_CHECKING:
    from app.users.models import User


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(
        "audit_log_id",
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    user_id: Mapped[int | None] = mapped_column(
        "user_id",
        BigInteger,
        ForeignKey(
            "user.user_id",
            ondelete="SET NULL"
        ),
        nullable=True,
        index=True,
    )
    action: Mapped[AuditEventType] = mapped_column(
        "action",
        Enum(
            AuditEventType,
            name="audit_action",
            native_enum=False
        ),
        nullable=False,
    )
    entity_type: Mapped[AuditEntityType | None] = mapped_column(
        "entity_type",
        Enum(
            AuditEntityType,
            name="audit_entity_type",
            native_enum=False
        ),
        nullable=True,
    )
    entity_id: Mapped[int | None] = mapped_column(
        "entity_id",
        BigInteger,
        nullable=True,
    )
    details: Mapped[dict[str, Any] | None] = mapped_column(
        "details",
        JSONB,
        nullable=True,
    )
    ip_address: Mapped[str | None] = mapped_column(
        "ip_address",
        String(45),
        nullable=True,
    )
    user_agent: Mapped[str | None] = mapped_column(
        "user_agent",
        String(255),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    user: Mapped["User | None"] = relationship("User", lazy="selectin")

    __table_args__ = (
        Index(
            "ix_audit_log_created_at_action",
            created_at.desc(),
            "action"
        ),
        Index(
            "ix_audit_log_entity",
            "entity_type",
            "entity_id"
        ),
        Index(
            "ix_audit_log_user_created",
            "user_id",
            created_at.desc()
        ),
    )

    def __repr__(self) -> str:
        return (
            f"AuditLog(id={self.id!r}, "
            f"action={self.action!r}, "
            f"user_id={self.user_id!r})"
        )
