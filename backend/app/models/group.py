from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship
from app.db.base import Base


class Group(Base):
    __tablename__ = "groups"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    code = Column(String(50), index=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    is_deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    # Relationships
    workspace = relationship("Workspace", back_populates="owned_groups")
    creator = relationship("User", foreign_keys=[created_by])
    memberships = relationship(
        "GroupMembership",
        primaryjoin="Group.id == GroupMembership.group_id",
        foreign_keys="[GroupMembership.group_id]",
        back_populates="group",
        cascade="all, delete-orphan",
    )
    active_memberships = relationship(
        "GroupMembership",
        primaryjoin="and_(Group.id == GroupMembership.group_id, GroupMembership.status == 'ACTIVE')",
        foreign_keys="[GroupMembership.group_id]",
        viewonly=True,
    )
    enrolled_workspaces = relationship("WorkspaceGroup", back_populates="group", cascade="all, delete-orphan")
    projects = relationship("Project", back_populates="group", cascade="all, delete-orphan")
    announcements = relationship(
        "GroupAnnouncement",
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="GroupAnnouncement.created_at",
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "code", name="uq_group_workspace_code"),
        UniqueConstraint("workspace_id", "id", name="uq_group_workspace_id"),
    )

    def __repr__(self):
        return f"<Group id={self.id} workspace_id='{self.workspace_id}' name='{self.name}' code='{self.code}' is_deleted={self.is_deleted}>"


class GroupMembership(Base):
    __tablename__ = "group_memberships"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(32), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True)  # "ACTIVE" | "INACTIVE" | "REMOVED"
    joined_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    left_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    group = relationship(
        "Group",
        primaryjoin="Group.id == GroupMembership.group_id",
        foreign_keys="[GroupMembership.group_id]",
        back_populates="memberships",
    )
    user = relationship("User", back_populates="group_memberships")

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "group_id"],
            ["groups.workspace_id", "groups.id"],
            ondelete="CASCADE",
            name="fk_gm_workspace_group",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="CASCADE",
            name="fk_gm_workspace_membership",
        ),
        Index(
            "uq_gm_active_user_per_workspace",
            "workspace_id",
            "user_id",
            unique=True,
            sqlite_where=text("status = 'ACTIVE'"),
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_group_memberships_group_status", "group_id", "status"),
        CheckConstraint("status IN ('ACTIVE', 'INACTIVE', 'REMOVED')", name="chk_gm_status_valid"),
    )

    def __repr__(self):
        return f"<GroupMembership workspace_id='{self.workspace_id}' group_id={self.group_id} user_id={self.user_id} status={self.status}>"


class GroupAnnouncement(Base):
    __tablename__ = "group_announcements"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    group_id = Column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    message_type = Column(String(24), nullable=False, default="MESSAGE", server_default="MESSAGE")
    title = Column(String(200), nullable=True)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    group = relationship("Group", back_populates="announcements")
    author = relationship("User")

    def __repr__(self):
        return f"<GroupAnnouncement id={self.id} group_id={self.group_id} type={self.message_type}>"
