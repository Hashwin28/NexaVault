"""
User and Authentication Data Models Module.

Defines SQLAlchemy ORM entities for user accounts, role-based authorization,
refresh tokens for session persistence, and email verification / reset tokens.
"""

from datetime import datetime, timezone
from sqlalchemy import Column, Integer, BigInteger, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from app.db.base import Base

class User(Base):
    """
    User entity representing students, faculty, and administrative staff members.
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(255), nullable=False)
    roll_number = Column(String(100), nullable=True, index=True)
    role = Column(String(50), default="student", nullable=False)  # "student" | "staff" | "administrator"
    department = Column(String(100), nullable=True, index=True)  # dept scope for administrators
    github_username = Column(String(100), unique=True, nullable=True, index=True)  # Verified GitHub login
    github_user_id = Column(BigInteger, unique=True, nullable=True, index=True)  # Stable GitHub numeric user ID
    is_active = Column(Boolean, default=True, nullable=False)
    token_version = Column(Integer, default=0, server_default="0", nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    # Relationships
    workspace_memberships = relationship("WorkspaceMembership", back_populates="user", cascade="all, delete-orphan")
    group_memberships = relationship("GroupMembership", back_populates="user", cascade="all, delete-orphan")

    @property
    def membership(self):
        """Backward-compatible helper returning the first ACTIVE GroupMembership if present."""
        for m in self.group_memberships:
            if getattr(m, "status", "ACTIVE") == "ACTIVE":
                return m
        return None

    def __repr__(self):
        return f"<User id={self.id} email={self.email} role={self.role}>"

class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(255), unique=True, nullable=False, index=True)
    family_id = Column(String(64), nullable=False, index=True)
    replaced_by_hash = Column(String(255), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    user = relationship("User")

class EmailToken(Base):
    __tablename__ = "email_tokens"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(255), unique=True, nullable=False, index=True)
    token_type = Column(String(50), nullable=False)  # "verification" | "password_reset"
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    user = relationship("User")
