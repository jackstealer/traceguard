"""e-filing data on investigations; SCIM external ids on users and teams

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('investigations') as b:
        b.add_column(sa.Column('filing_data', sa.Text(), nullable=True))
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('scim_external_id', sa.String(255), nullable=True))
        b.create_unique_constraint('uq_users_scim_external_id', ['scim_external_id'])
    with op.batch_alter_table('teams') as b:
        b.add_column(sa.Column('scim_external_id', sa.String(255), nullable=True))
        b.create_unique_constraint('uq_teams_scim_external_id', ['scim_external_id'])


def downgrade() -> None:
    with op.batch_alter_table('teams') as b:
        b.drop_constraint('uq_teams_scim_external_id', type_='unique')
        b.drop_column('scim_external_id')
    with op.batch_alter_table('users') as b:
        b.drop_constraint('uq_users_scim_external_id', type_='unique')
        b.drop_column('scim_external_id')
    with op.batch_alter_table('investigations') as b:
        b.drop_column('filing_data')
