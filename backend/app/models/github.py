from datetime import datetime, timezone
from sqlalchemy import Column, Integer, BigInteger, String, Boolean, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from app.db.base import Base


class GithubLink(Base):
    __tablename__ = "github_links"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    repo_url = Column(String(512), nullable=False)
    repo_owner = Column(String(100), nullable=True, index=True)
    repo_name = Column(String(100), nullable=True, index=True)
    github_repo_id = Column(BigInteger, nullable=True, index=True)
    default_branch = Column(String(255), nullable=True)
    is_private = Column(Boolean, default=False, nullable=False)
    linked_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    sync_status = Column(String(32), default="NEVER_SYNCED", nullable=False)
    sync_error = Column(Text, nullable=True)
    sync_error_code = Column(String(64), nullable=True)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_attempt_at = Column(DateTime(timezone=True), nullable=True)
    last_synced_commit_sha = Column(String(64), nullable=True)
    total_commits_count = Column(Integer, default=0, nullable=False)
    webhook_last_delivery_id = Column(String(100), nullable=True)
    webhook_last_received_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    project = relationship("Project", back_populates="github_link")
    user = relationship("User")
    commits = relationship(
        "GithubCommit",
        back_populates="github_link",
        cascade="all, delete-orphan",
        order_by="desc(GithubCommit.committed_at)",
    )


class GithubCommit(Base):
    __tablename__ = "github_commits"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    github_link_id = Column(Integer, ForeignKey("github_links.id", ondelete="CASCADE"), nullable=False, index=True)
    commit_sha = Column(String(100), nullable=False, index=True)
    commit_message = Column(Text, nullable=False)
    author_name = Column(String(255), nullable=False)
    author_email = Column(String(255), nullable=True)
    github_author_id = Column(BigInteger, nullable=True, index=True)
    github_author_login = Column(String(100), nullable=True, index=True)
    author_avatar_url = Column(String(512), nullable=True)
    contributor_key = Column(String(255), nullable=False, default="", index=True)
    committed_at = Column(DateTime(timezone=True), nullable=False)

    github_link = relationship("GithubLink", back_populates="commits")

    __table_args__ = (
        UniqueConstraint("github_link_id", "commit_sha", name="uq_github_link_commit_sha"),
        Index("ix_github_commits_link_committed_desc", "github_link_id", committed_at.desc()),
    )


class GithubContributorMapping(Base):
    """
    Explicit verified mapping between a NexaVault project team member and a GitHub identity.
    Never inferred automatically from display names.
    """
    __tablename__ = "github_contributor_mappings"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    github_login = Column(String(100), nullable=False, index=True)
    github_user_id = Column(BigInteger, nullable=True, index=True)
    verified_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    project = relationship("Project")
    user = relationship("User", foreign_keys=[user_id])
    verifier = relationship("User", foreign_keys=[verified_by])

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_member_github_mapping"),
        UniqueConstraint("project_id", "github_login", name="uq_project_login_github_mapping"),
    )


class GithubWebhookDelivery(Base):
    """
    Idempotency log for received GitHub webhook deliveries (keyed by X-GitHub-Delivery).
    """
    __tablename__ = "github_webhook_deliveries"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    delivery_id = Column(String(100), nullable=False, unique=True, index=True)
    event_type = Column(String(64), nullable=False)
    repo_full_name = Column(String(255), nullable=True)
    status = Column(String(32), default="PROCESSED", nullable=False)
    received_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

