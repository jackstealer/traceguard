"""production hardening: user security fields, alert SLA, watchlists, auto-detect

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'))
        b.add_column(sa.Column('totp_secret', sa.String(64), nullable=True))
        b.add_column(sa.Column('totp_pending', sa.String(64), nullable=True))
        b.add_column(sa.Column('failed_logins', sa.Integer(), nullable=False, server_default='0'))
        b.add_column(sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table('alerts') as b:
        b.add_column(sa.Column('due_at', sa.DateTime(timezone=True), nullable=True))
        b.create_index('ix_alerts_due_at', ['due_at'])
    with op.batch_alter_table('datasets') as b:
        b.add_column(sa.Column('auto_detect', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        'watchlist_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('list_name', sa.String(100), nullable=False),
        sa.Column('identifier', sa.String(255), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', name='fk_watchlist_entries_created_by_users'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_watchlist_entries'),
        sa.UniqueConstraint('list_name', 'identifier', name='uq_watchlist_entries_list_name'),
    )
    op.create_index('ix_watchlist_entries_identifier', 'watchlist_entries', ['identifier'])
    # Existing alerts get a due date from their priority (high 7d, medium 14d, low 30d).
    op.execute("UPDATE alerts SET due_at = created_at + CASE priority "
               "WHEN 'high' THEN INTERVAL '7 days' WHEN 'medium' THEN INTERVAL '14 days' ELSE INTERVAL '30 days' END"
               if op.get_bind().dialect.name == 'postgresql' else
               "UPDATE alerts SET due_at = datetime(created_at, CASE priority WHEN 'high' THEN '+7 days' "
               "WHEN 'medium' THEN '+14 days' ELSE '+30 days' END)")


def downgrade() -> None:
    op.drop_index('ix_watchlist_entries_identifier', 'watchlist_entries')
    op.drop_table('watchlist_entries')
    with op.batch_alter_table('datasets') as b:
        b.drop_column('auto_detect')
    with op.batch_alter_table('alerts') as b:
        b.drop_index('ix_alerts_due_at')
        b.drop_column('due_at')
    with op.batch_alter_table('users') as b:
        for c in ('last_login_at', 'locked_until', 'failed_logins', 'totp_pending', 'totp_secret', 'token_version'):
            b.drop_column(c)
