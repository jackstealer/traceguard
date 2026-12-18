"""field-level encryption: personal-data columns become text that may hold ciphertext

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

JSON_COLS = [('customers', 'metadata'), ('accounts', 'metadata'), ('devices', 'metadata'), ('transactions', 'metadata')]
TEXT_COLS = [('transactions', 'reference', sa.String(255)), ('users', 'totp_secret', sa.String(64)),
             ('users', 'totp_pending', sa.String(64))]


def upgrade() -> None:
    pg = op.get_bind().dialect.name == 'postgresql'
    for table, col in JSON_COLS:
        with op.batch_alter_table(table) as b:
            b.alter_column(col, type_=sa.Text(), existing_nullable=False,
                           **({'postgresql_using': f'{col}::text'} if pg else {}))
    for table, col, old in TEXT_COLS:
        with op.batch_alter_table(table) as b:
            b.alter_column(col, type_=sa.Text(), existing_type=old, existing_nullable=True)


def downgrade() -> None:
    # Only valid while the data is unencrypted (decrypt by clearing DATA_ENCRYPTION_KEYS is not possible).
    pg = op.get_bind().dialect.name == 'postgresql'
    for table, col, old in TEXT_COLS:
        with op.batch_alter_table(table) as b:
            b.alter_column(col, type_=old, existing_type=sa.Text(), existing_nullable=True)
    for table, col in JSON_COLS:
        with op.batch_alter_table(table) as b:
            b.alter_column(col, type_=postgresql.JSONB() if pg else sa.JSON(), existing_type=sa.Text(),
                           existing_nullable=False, **({'postgresql_using': f'{col}::jsonb'} if pg else {}))
