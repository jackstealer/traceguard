"""One account per SSO identity; indexes for the case-insensitive sign-in lookups

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index('uq_users_oidc_identity', 'users', ['oidc_issuer', 'oidc_subject'], unique=True)
    op.create_index('ix_users_username_lower', 'users', [sa.text('lower(username)')])
    op.create_index('ix_users_email_lower', 'users', [sa.text('lower(email)')])


def downgrade() -> None:
    op.drop_index('ix_users_email_lower', table_name='users')
    op.drop_index('ix_users_username_lower', table_name='users')
    op.drop_index('uq_users_oidc_identity', table_name='users')
