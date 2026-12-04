"""add_github_contribution_analytics

Revision ID: j0k1l2m3n4o5
Revises: i9j0k1l2m3n4
Create Date: 2026-12-04 13:50:00.000000

Adds:
  - users.github_username and users.github_user_id for verified GitHub identities
  - Extended metadata and sync status columns on github_links
  - Extended author identity columns, contributor_key, and unique SHA constraint on github_commits
  - github_contributor_mappings table for explicit Staff/verified team member mapping
  - github_webhook_deliveries table for idempotent webhook processing
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "j0k1l2m3n4o5"
down_revision: Union[str, None] = "i9j0k1l2m3n4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Users: verified GitHub identity fields
    op.add_column("users", sa.Column("github_username", sa.String(100), nullable=True))
    op.add_column("users", sa.Column("github_user_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_users_github_username", "users", ["github_username"], unique=True)
    op.create_index("ix_users_github_user_id", "users", ["github_user_id"], unique=True)

    # 2. GithubLinks: repo metadata & synchronization state
    op.add_column("github_links", sa.Column("repo_owner", sa.String(100), nullable=True))
    op.add_column("github_links", sa.Column("repo_name", sa.String(100), nullable=True))
    op.add_column("github_links", sa.Column("github_repo_id", sa.BigInteger(), nullable=True))
    op.add_column("github_links", sa.Column("default_branch", sa.String(255), nullable=True))
    op.add_column("github_links", sa.Column("is_private", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("github_links", sa.Column("sync_status", sa.String(32), server_default="NEVER_SYNCED", nullable=False))
    op.add_column("github_links", sa.Column("sync_error", sa.Text(), nullable=True))
    op.add_column("github_links", sa.Column("sync_error_code", sa.String(64), nullable=True))
    op.add_column("github_links", sa.Column("last_sync_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("github_links", sa.Column("last_synced_commit_sha", sa.String(64), nullable=True))
    op.add_column("github_links", sa.Column("total_commits_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("github_links", sa.Column("webhook_last_delivery_id", sa.String(100), nullable=True))
    op.add_column("github_links", sa.Column("webhook_last_received_at", sa.DateTime(timezone=True), nullable=True))

    op.create_index("ix_github_links_repo_owner", "github_links", ["repo_owner"])
    op.create_index("ix_github_links_repo_name", "github_links", ["repo_name"])
    op.create_index("ix_github_links_github_repo_id", "github_links", ["github_repo_id"])

    # 3. GithubCommits: stable contributor identity + unique (github_link_id, commit_sha)
    op.add_column("github_commits", sa.Column("author_email", sa.String(255), nullable=True))
    op.add_column("github_commits", sa.Column("github_author_id", sa.BigInteger(), nullable=True))
    op.add_column("github_commits", sa.Column("github_author_login", sa.String(100), nullable=True))
    op.add_column("github_commits", sa.Column("author_avatar_url", sa.String(512), nullable=True))
    op.add_column("github_commits", sa.Column("contributor_key", sa.String(255), server_default="", nullable=False))

    op.create_index("ix_github_commits_github_author_id", "github_commits", ["github_author_id"])
    op.create_index("ix_github_commits_github_author_login", "github_commits", ["github_author_login"])
    op.create_index("ix_github_commits_contributor_key", "github_commits", ["contributor_key"])

    # Deduplicate any pre-existing duplicate commit SHAs before adding unique constraint
    if dialect == "postgresql":
        op.execute(
            """
            DELETE FROM github_commits a
            USING github_commits b
            WHERE a.id < b.id
              AND a.github_link_id = b.github_link_id
              AND a.commit_sha = b.commit_sha
            """
        )
        op.execute(
            """
            UPDATE github_commits
            SET contributor_key = 'git_name:' || LOWER(TRIM(author_name))
            WHERE contributor_key = '' AND author_name IS NOT NULL AND TRIM(author_name) <> ''
            """
        )
        op.create_unique_constraint("uq_github_link_commit_sha", "github_commits", ["github_link_id", "commit_sha"])
    else:
        with op.batch_alter_table("github_commits") as batch_op:
            batch_op.create_unique_constraint("uq_github_link_commit_sha", ["github_link_id", "commit_sha"])

    # 4. GithubContributorMappings table
    op.create_table(
        "github_contributor_mappings",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("github_login", sa.String(100), nullable=False),
        sa.Column("github_user_id", sa.BigInteger(), nullable=True),
        sa.Column("verified_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_member_github_mapping"),
        sa.UniqueConstraint("project_id", "github_login", name="uq_project_login_github_mapping"),
    )
    op.create_index("ix_github_contributor_mappings_id", "github_contributor_mappings", ["id"])
    op.create_index("ix_github_contributor_mappings_project_id", "github_contributor_mappings", ["project_id"])
    op.create_index("ix_github_contributor_mappings_user_id", "github_contributor_mappings", ["user_id"])
    op.create_index("ix_github_contributor_mappings_github_login", "github_contributor_mappings", ["github_login"])
    op.create_index("ix_github_contributor_mappings_github_user_id", "github_contributor_mappings", ["github_user_id"])

    # 5. GithubWebhookDeliveries table
    op.create_table(
        "github_webhook_deliveries",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("delivery_id", sa.String(100), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("repo_full_name", sa.String(255), nullable=True),
        sa.Column("status", sa.String(32), server_default="PROCESSED", nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_github_webhook_deliveries_id", "github_webhook_deliveries", ["id"])
    op.create_index("ix_github_webhook_deliveries_delivery_id", "github_webhook_deliveries", ["delivery_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_github_webhook_deliveries_delivery_id", table_name="github_webhook_deliveries")
    op.drop_index("ix_github_webhook_deliveries_id", table_name="github_webhook_deliveries")
    op.drop_table("github_webhook_deliveries")

    op.drop_index("ix_github_contributor_mappings_github_user_id", table_name="github_contributor_mappings")
    op.drop_index("ix_github_contributor_mappings_github_login", table_name="github_contributor_mappings")
    op.drop_index("ix_github_contributor_mappings_user_id", table_name="github_contributor_mappings")
    op.drop_index("ix_github_contributor_mappings_project_id", table_name="github_contributor_mappings")
    op.drop_index("ix_github_contributor_mappings_id", table_name="github_contributor_mappings")
    op.drop_table("github_contributor_mappings")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("uq_github_link_commit_sha", "github_commits", type_="unique")
    else:
        with op.batch_alter_table("github_commits") as batch_op:
            batch_op.drop_constraint("uq_github_link_commit_sha", type_="unique")

    op.drop_index("ix_github_commits_contributor_key", table_name="github_commits")
    op.drop_index("ix_github_commits_github_author_login", table_name="github_commits")
    op.drop_index("ix_github_commits_github_author_id", table_name="github_commits")
    op.drop_column("github_commits", "contributor_key")
    op.drop_column("github_commits", "author_avatar_url")
    op.drop_column("github_commits", "github_author_login")
    op.drop_column("github_commits", "github_author_id")
    op.drop_column("github_commits", "author_email")

    op.drop_index("ix_github_links_github_repo_id", table_name="github_links")
    op.drop_index("ix_github_links_repo_name", table_name="github_links")
    op.drop_index("ix_github_links_repo_owner", table_name="github_links")
    op.drop_column("github_links", "webhook_last_received_at")
    op.drop_column("github_links", "webhook_last_delivery_id")
    op.drop_column("github_links", "total_commits_count")
    op.drop_column("github_links", "last_synced_commit_sha")
    op.drop_column("github_links", "last_sync_attempt_at")
    op.drop_column("github_links", "sync_error_code")
    op.drop_column("github_links", "sync_error")
    op.drop_column("github_links", "sync_status")
    op.drop_column("github_links", "is_private")
    op.drop_column("github_links", "default_branch")
    op.drop_column("github_links", "github_repo_id")
    op.drop_column("github_links", "repo_name")
    op.drop_column("github_links", "repo_owner")

    op.drop_index("ix_users_github_user_id", table_name="users")
    op.drop_index("ix_users_github_username", table_name="users")
    op.drop_column("users", "github_user_id")
    op.drop_column("users", "github_username")
