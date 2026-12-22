from datetime import datetime, timezone, timedelta
from sqlalchemy import CheckConstraint, Column, Integer, String, Boolean, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from app.db.base import Base

class Workspace(Base):
    __tablename__ = "workspaces"

    id = Column(String(100), primary_key=True, index=True)  # Workspace Enrollment ID (e.g. "CS204-DSA")
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    term = Column(String(100), nullable=False)
    department = Column(String(100), nullable=True, index=True)  # dept tag for administrator scoping
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    is_open = Column(Boolean, default=True, nullable=False)
    is_archived = Column(Boolean, default=False, nullable=False)
    require_separate_approver = Column(Boolean, default=False, server_default="false", nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    # Relationships
    owner = relationship("User", foreign_keys=[owner_id])
    memberships = relationship("WorkspaceMembership", back_populates="workspace", cascade="all, delete-orphan")
    staff_members = relationship("WorkspaceStaff", back_populates="workspace", cascade="all, delete-orphan")
    staff_requests = relationship("WorkspaceStaffRequest", back_populates="workspace", cascade="all, delete-orphan")
    owned_groups = relationship("Group", back_populates="workspace", cascade="all, delete-orphan")
    enrolled_groups = relationship("WorkspaceGroup", back_populates="workspace", cascade="all, delete-orphan")
    notices = relationship("WorkspaceNotice", back_populates="workspace", cascade="all, delete-orphan")
    review_rounds = relationship("ReviewRound", back_populates="workspace", cascade="all, delete-orphan", order_by="ReviewRound.order_index")
    projects = relationship("Project", back_populates="workspace", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Workspace id='{self.id}' name='{self.name}' is_open={self.is_open}>"


class WorkspaceMembership(Base):
    """Explicit user participation and lifecycle status within a single Workspace."""
    __tablename__ = "workspace_memberships"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(50), default="STUDENT", server_default="STUDENT", nullable=False)  # "STUDENT" | "STAFF" | "WORKSPACE_AUTHORITY"
    status = Column(String(32), default="ACTIVE", server_default="ACTIVE", nullable=False)  # "INVITED" | "ACTIVE" | "SUSPENDED" | "REMOVED" | "LEFT"
    joined_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    workspace = relationship("Workspace", back_populates="memberships")
    user = relationship("User", back_populates="workspace_memberships")

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_membership_user"),
        Index("ix_workspace_memberships_user_status", "user_id", "status"),
        Index("ix_workspace_memberships_ws_status_user", "workspace_id", "status", "user_id"),
        CheckConstraint("role IN ('STUDENT', 'STAFF', 'WORKSPACE_AUTHORITY')", name="chk_wm_role_valid"),
        CheckConstraint("status IN ('INVITED', 'ACTIVE', 'SUSPENDED', 'REMOVED', 'LEFT')", name="chk_wm_status_valid"),
    )

    def __repr__(self):
        return f"<WorkspaceMembership workspace_id='{self.workspace_id}' user_id={self.user_id} role={self.role} status={self.status}>"

class WorkspaceStaff(Base):
    __tablename__ = "workspace_staff"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(50), default="costaff", nullable=False)  # "owner" | "costaff"
    assigned_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    workspace = relationship("Workspace", back_populates="staff_members")
    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_staff"),
    )

class WorkspaceStaffRequest(Base):
    __tablename__ = "workspace_staff_requests"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    requester_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(50), default="pending", nullable=False)  # "pending" | "approved" | "rejected"
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    workspace = relationship("Workspace", back_populates="staff_requests")
    requester = relationship("User")

    __table_args__ = (
        UniqueConstraint("workspace_id", "requester_id", name="uq_workspace_staff_request"),
    )

class WorkspaceGroup(Base):
    __tablename__ = "workspace_groups"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    enrolled_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    enrolled_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    workspace = relationship("Workspace", back_populates="enrolled_groups")
    group = relationship("Group", back_populates="enrolled_workspaces")
    enrolled_by_user = relationship("User")

    __table_args__ = (
        UniqueConstraint("workspace_id", "group_id", name="uq_workspace_group_enrollment"),
    )

class WorkspaceNotice(Base):
    __tablename__ = "workspace_notices"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(String(100), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    body = Column(Text, nullable=False)
    image_url = Column(Text, nullable=True)
    image_key = Column(String(255), nullable=True)
    thumbnail_url = Column(Text, nullable=True)
    is_pinned = Column(Boolean, default=False, nullable=False)
    is_archived = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)
    expires_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc) + timedelta(hours=24), nullable=False, index=True)

    workspace = relationship("Workspace", back_populates="notices")
    author = relationship("User")

    __table_args__ = (
        Index(
            "ix_workspace_notices_ws_active_feed",
            "workspace_id",
            "is_archived",
            is_pinned.desc(),
            created_at.desc(),
            id.desc(),
        ),
    )
