"""teams and dataset access, worker heartbeats, shared rate limits, API keys, four-eyes, SSO identity

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')


def upgrade() -> None:
    op.create_table(
        'teams',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('description', sa.String(500), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_teams'),
        sa.UniqueConstraint('name', name='uq_teams_name'),
    )
    op.create_table(
        'team_members',
        sa.Column('team_id', sa.Integer(), sa.ForeignKey('teams.id', ondelete='CASCADE', name='fk_team_members_team_id_teams'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE', name='fk_team_members_user_id_users'), nullable=False),
        sa.PrimaryKeyConstraint('team_id', 'user_id', name='pk_team_members'),
    )
    with op.batch_alter_table('datasets') as b:
        b.add_column(sa.Column('team_id', sa.Integer(), nullable=True))
        b.create_foreign_key('fk_datasets_team_id_teams', 'teams', ['team_id'], ['id'], ondelete='SET NULL')
        b.create_index('ix_datasets_team_id', ['team_id'])
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('oidc_issuer', sa.String(255), nullable=True))
        b.add_column(sa.Column('oidc_subject', sa.String(255), nullable=True))
        b.create_unique_constraint('uq_users_oidc_issuer', ['oidc_issuer', 'oidc_subject'])
    with op.batch_alter_table('alerts') as b:
        b.add_column(sa.Column('pending_status', sa.String(32), nullable=True))
        b.add_column(sa.Column('closure_requested_by', sa.Integer(), nullable=True))
        b.add_column(sa.Column('closure_requested_at', sa.DateTime(timezone=True), nullable=True))
        b.create_foreign_key('fk_alerts_closure_requested_by_users', 'users', ['closure_requested_by'], ['id'])
    with op.batch_alter_table('detection_runs') as b:
        b.add_column(sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        'api_keys',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('key_prefix', sa.String(16), nullable=False),
        sa.Column('key_hash', sa.String(64), nullable=False),
        sa.Column('scopes', JSONType, nullable=False),
        sa.Column('dataset_id', sa.Integer(), sa.ForeignKey('datasets.id', ondelete='CASCADE', name='fk_api_keys_dataset_id_datasets'), nullable=True),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', name='fk_api_keys_created_by_users'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id', name='pk_api_keys'),
        sa.UniqueConstraint('key_hash', name='uq_api_keys_key_hash'),
    )
    op.create_table(
        'rate_limit_counters',
        sa.Column('key', sa.String(200), nullable=False),
        sa.Column('window_start', sa.Integer(), nullable=False),
        sa.Column('count', sa.Integer(), nullable=False, server_default='0'),
        sa.PrimaryKeyConstraint('key', 'window_start', name='pk_rate_limit_counters'),
    )


def downgrade() -> None:
    op.drop_table('rate_limit_counters')
    op.drop_table('api_keys')
    with op.batch_alter_table('detection_runs') as b:
        b.drop_column('heartbeat_at')
    with op.batch_alter_table('alerts') as b:
        b.drop_constraint('fk_alerts_closure_requested_by_users', type_='foreignkey')
        for c in ('closure_requested_at', 'closure_requested_by', 'pending_status'):
            b.drop_column(c)
    with op.batch_alter_table('users') as b:
        b.drop_constraint('uq_users_oidc_issuer', type_='unique')
        b.drop_column('oidc_subject')
        b.drop_column('oidc_issuer')
    with op.batch_alter_table('datasets') as b:
        b.drop_index('ix_datasets_team_id')
        b.drop_constraint('fk_datasets_team_id_teams', type_='foreignkey')
        b.drop_column('team_id')
    op.drop_table('team_members')
    op.drop_table('teams')
